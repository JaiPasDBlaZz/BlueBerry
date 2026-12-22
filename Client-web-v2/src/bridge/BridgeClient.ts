import type { ClientMessage, Json, Params, ResultMessage } from "./protocol.ts";
import { parseServerMessage } from "./protocol.ts";

// Bridge client (protocol 0.1), with no React dependency: one socket, an immutable state
// replaced on every change (useSyncExternalStore-compatible), `watch` / `command`
// requests that return a promise resolved by the `result` with the same id.

export type Status = "idle" | "connecting" | "open" | "reconnecting" | "closed";

export interface Entry {
  value: Json;
  changedAt: number; // timestamp (ms) of the last change received
  changes: number; // number of changes received since the last `state`
}

export interface BridgeState {
  status: Status;
  server: string | null; // name returned by the `welcome`
  paths: readonly string[]; // watched paths (last `watch` sent)
  values: Readonly<Record<string, Entry>>;
  seq: number | null;
  received: { states: number; changes: number; bytes: number };
}

export interface Reply {
  ok: boolean;
  code: number; // HTTP code of the result; 0 if no reply (disconnection, timeout)
  op: string;
  result: Json | undefined;
  error: string | null;
  rtt: number; // ms between sending and the `result`
}

export interface WireEvent {
  dir: "in" | "out";
  raw: string;
  at: number;
}

export interface BridgeClientOptions {
  url: string; // e.g. ws://localhost:17112
  paths?: readonly string[];
  timeoutMs?: number;
  WebSocketImpl?: typeof WebSocket;
  now?: () => number;
}

interface Pending {
  op: string;
  sentAt: number;
  timer: ReturnType<typeof setTimeout>;
  resolve: (reply: Reply) => void;
}

const RETRY_MIN_MS = 500;
const RETRY_MAX_MS = 5000;

export class BridgeClient {
  private state: BridgeState;
  private socket: WebSocket | null = null;
  private readonly pending = new Map<string, Pending>();
  private readonly listeners = new Set<() => void>();
  private readonly wireListeners = new Set<(event: WireEvent) => void>();
  private nextId = 1;
  private retryMs = RETRY_MIN_MS;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private wanted = false; // the user wants to be connected (otherwise no reconnection)
  private readonly WS: typeof WebSocket;
  private readonly now: () => number;
  private readonly timeoutMs: number;

  constructor(private readonly options: BridgeClientOptions) {
    this.WS = options.WebSocketImpl ?? WebSocket;
    this.now = options.now ?? (() => performance.now());
    this.timeoutMs = options.timeoutMs ?? 8000;
    this.state = {
      status: "idle",
      server: null,
      paths: options.paths ?? [],
      values: {},
      seq: null,
      received: { states: 0, changes: 0, bytes: 0 },
    };
  }

  // --- subscription (useSyncExternalStore) --------------------------------

  getState = (): BridgeState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  onWire(listener: (event: WireEvent) => void): () => void {
    this.wireListeners.add(listener);
    return () => this.wireListeners.delete(listener);
  }

  // --- connection ------------------------------------------------------------

  connect(): void {
    this.wanted = true;
    this.open();
  }

  disconnect(): void {
    this.wanted = false;
    this.clearRetry();
    const socket = this.socket;
    this.socket = null;
    socket?.close();
    this.failPending("disconnected");
    this.set({ status: "closed" });
  }

  // --- requests ------------------------------------------------------------

  /** Replace the watched list; the server replies then sends a full `state`. */
  watch(paths: readonly string[]): Promise<Reply> {
    const list = [...new Set(paths.map((p) => p.trim()).filter(Boolean))];
    this.set({ paths: list });
    return this.request({ type: "watch", id: "", paths: list }, "watch");
  }

  command(op: string, params: Params = {}): Promise<Reply> {
    return this.request({ type: "command", id: "", op, params }, op);
  }

  // --- internal --------------------------------------------------------------

  private open(): void {
    this.clearRetry();
    this.socket?.close();
    this.set({ status: this.state.status === "open" ? "reconnecting" : "connecting" });
    let socket: WebSocket;
    try {
      socket = new this.WS(`${this.options.url.replace(/\/+$/, "")}/`);
    } catch {
      this.scheduleRetry();
      return;
    }
    this.socket = socket;
    socket.onopen = () => {
      if (this.socket !== socket) return;
      this.retryMs = RETRY_MIN_MS;
      this.set({ status: "open" });
      void this.watch(this.state.paths); // (re)subscription: a full `state` follows
    };
    socket.onmessage = (event: MessageEvent) => {
      if (this.socket === socket) this.receive(String(event.data));
    };
    socket.onclose = () => {
      if (this.socket !== socket) return;
      this.socket = null;
      this.failPending("connection closed");
      if (this.wanted) this.scheduleRetry();
      else this.set({ status: "closed" });
    };
  }

  private scheduleRetry(): void {
    if (!this.wanted) return;
    this.set({ status: "reconnecting" });
    this.retryTimer = setTimeout(() => this.open(), this.retryMs);
    this.retryMs = Math.min(this.retryMs * 2, RETRY_MAX_MS);
  }

  private clearRetry(): void {
    if (this.retryTimer !== null) clearTimeout(this.retryTimer);
    this.retryTimer = null;
  }

  private request(message: ClientMessage, op: string): Promise<Reply> {
    const id = `r${this.nextId++}`;
    const socket = this.socket;
    if (!socket || socket.readyState !== this.WS.OPEN) {
      return Promise.resolve(failure(op, "not connected", 0));
    }
    const raw = JSON.stringify({ ...message, id });
    return new Promise((resolve) => {
      const sentAt = this.now();
      const timer = setTimeout(() => {
        this.pending.delete(id);
        resolve(failure(op, "no reply from the bridge", this.now() - sentAt));
      }, this.timeoutMs);
      this.pending.set(id, { op, sentAt, timer, resolve });
      socket.send(raw);
      this.emitWire("out", raw);
    });
  }

  private receive(raw: string): void {
    this.emitWire("in", raw);
    const received = { ...this.state.received, bytes: this.state.received.bytes + raw.length };
    const msg = parseServerMessage(raw);
    if (msg === null) {
      this.set({ received });
      return;
    }
    switch (msg.type) {
      case "welcome":
        this.set({ received, server: `${msg.server} ${msg.protocol_version}` });
        break;
      case "result":
        this.set({ received });
        this.settle(msg);
        break;
      case "state":
        this.set({
          received: { ...received, states: received.states + 1 },
          seq: msg.seq,
          values: this.merge({}, msg.values),
        });
        break;
      case "changes":
        this.set({
          received: { ...received, changes: received.changes + 1 },
          seq: msg.seq,
          values: this.merge(this.state.values, msg.values),
        });
        break;
      case "error":
        this.set({ received });
        if (msg.id != null) this.settle({ type: "result", id: msg.id, status: "error", code: 400, error: msg.error });
        break;
    }
  }

  private merge(base: Readonly<Record<string, Entry>>, incoming: Record<string, Json>): Record<string, Entry> {
    const at = Date.now();
    const next: Record<string, Entry> = { ...base };
    for (const [path, value] of Object.entries(incoming)) {
      const before = this.state.values[path];
      const same = before !== undefined && sameJson(before.value, value);
      next[path] = same ? before : { value, changedAt: at, changes: (base[path]?.changes ?? -1) + 1 };
    }
    return next;
  }

  private settle(msg: ResultMessage): void {
    const id = String(msg.id);
    const pending = this.pending.get(id);
    if (!pending) return;
    this.pending.delete(id);
    clearTimeout(pending.timer);
    pending.resolve({
      ok: msg.status === "ok",
      code: msg.code,
      op: msg.op ?? pending.op,
      result: msg.result,
      error: msg.error ?? null,
      rtt: this.now() - pending.sentAt,
    });
  }

  private failPending(reason: string): void {
    for (const pending of this.pending.values()) {
      clearTimeout(pending.timer);
      pending.resolve(failure(pending.op, reason, this.now() - pending.sentAt));
    }
    this.pending.clear();
  }

  private set(patch: Partial<BridgeState>): void {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener();
  }

  private emitWire(dir: "in" | "out", raw: string): void {
    const event = { dir, raw, at: Date.now() };
    for (const listener of this.wireListeners) listener(event);
  }
}

function failure(op: string, error: string, rtt: number): Reply {
  return { ok: false, code: 0, op, result: undefined, error, rtt };
}

function sameJson(a: Json, b: Json): boolean {
  return a === b || JSON.stringify(a) === JSON.stringify(b);
}
