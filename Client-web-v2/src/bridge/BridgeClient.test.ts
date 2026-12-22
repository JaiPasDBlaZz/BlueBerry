import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BridgeClient } from "./BridgeClient.ts";

// Fake WebSocket: records what is sent, lets the test play the server.
class FakeSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 3;
  static last: FakeSocket | null = null;
  readyState = FakeSocket.CONNECTING;
  sent: Record<string, unknown>[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;

  constructor(readonly url: string) {
    FakeSocket.last = this;
  }
  send(raw: string): void {
    this.sent.push(JSON.parse(raw) as Record<string, unknown>);
  }
  close(): void {
    this.readyState = FakeSocket.CLOSED;
    this.onclose?.();
  }
  // --- server side ---
  accept(): void {
    this.readyState = FakeSocket.OPEN;
    this.onopen?.();
  }
  push(message: unknown): void {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
  drop(): void {
    this.readyState = FakeSocket.CLOSED;
    this.onclose?.();
  }
}

function makeClient(paths: string[] = ["mode"]) {
  const client = new BridgeClient({
    url: "ws://localhost:17112",
    paths,
    timeoutMs: 1000,
    WebSocketImpl: FakeSocket as unknown as typeof WebSocket,
    now: () => Date.now(),
  });
  client.connect();
  const socket = FakeSocket.last!;
  return { client, socket };
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

describe("BridgeClient", () => {
  it("opens the given address and replays the watch on open", () => {
    const { client, socket } = makeClient(["mode", "scene.frame_current"]);
    expect(socket.url).toBe("ws://localhost:17112/");
    expect(client.getState().status).toBe("connecting");
    socket.accept();
    expect(client.getState().status).toBe("open");
    expect(socket.sent[0]).toMatchObject({ type: "watch", paths: ["mode", "scene.frame_current"] });
  });

  it("applies state then changes, counting only real changes", () => {
    const { client, socket } = makeClient(["mode", "scene.frame_current"]);
    socket.accept();
    socket.push({ type: "state", seq: 0, values: { mode: "OBJECT", "scene.frame_current": 1 } });
    const first = client.getState().values;
    expect(first.mode.value).toBe("OBJECT");
    expect(first.mode.changes).toBe(0);

    socket.push({ type: "changes", seq: 1, values: { "scene.frame_current": 2 } });
    const next = client.getState();
    expect(next.seq).toBe(1);
    expect(next.values["scene.frame_current"]).toMatchObject({ value: 2, changes: 1 });
    expect(next.values.mode).toBe(first.mode); // unchanged entry: same object
    expect(next.received).toMatchObject({ states: 1, changes: 1 });
  });

  it("resolves a command with the result of the same id and measures the round trip", async () => {
    const { client, socket } = makeClient();
    socket.accept();
    const pending = client.command("mode.set", { mode: "SCULPT" });
    const sent = socket.sent.at(-1)!;
    expect(sent).toMatchObject({ type: "command", op: "mode.set", params: { mode: "SCULPT" } });
    vi.advanceTimersByTime(4);
    socket.push({ type: "result", id: sent.id, status: "ok", code: 200, op: "mode.set", result: { mode: "SCULPT" } });
    const reply = await pending;
    expect(reply).toMatchObject({ ok: true, code: 200, op: "mode.set", result: { mode: "SCULPT" } });
    expect(reply.rtt).toBe(4);
  });

  it("a command without a reply fails on timeout, a disconnection fails right away", async () => {
    const { client, socket } = makeClient();
    socket.accept();
    const late = client.command("x");
    vi.advanceTimersByTime(1000);
    expect(await late).toMatchObject({ ok: false, code: 0, error: "no reply from the bridge" });

    const cut = client.command("y");
    socket.drop();
    expect(await cut).toMatchObject({ ok: false, error: "connection closed" });
  });

  it("without a connection, a command fails without sending anything", async () => {
    const { client, socket } = makeClient();
    expect(await client.command("x")).toMatchObject({ ok: false, error: "not connected" });
    expect(socket.sent).toHaveLength(0);
  });

  it("reconnects after a drop, not after disconnect()", () => {
    const { client, socket } = makeClient();
    socket.accept();
    socket.drop();
    expect(client.getState().status).toBe("reconnecting");
    vi.advanceTimersByTime(500);
    const second = FakeSocket.last!;
    expect(second).not.toBe(socket);
    second.accept();
    expect(client.getState().status).toBe("open");

    client.disconnect();
    expect(client.getState().status).toBe("closed");
    vi.advanceTimersByTime(10_000);
    expect(FakeSocket.last).toBe(second);
  });

  it("watch deduplicates and cleans up the paths", () => {
    const { client, socket } = makeClient([]);
    socket.accept();
    void client.watch([" mode ", "mode", "", "area.ui_type"]);
    expect(client.getState().paths).toEqual(["mode", "area.ui_type"]);
    expect(socket.sent.at(-1)).toMatchObject({ paths: ["mode", "area.ui_type"] });
  });
});
