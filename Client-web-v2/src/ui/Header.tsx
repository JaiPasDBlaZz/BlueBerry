import { useState } from "react";
import type { Status } from "../bridge/BridgeClient.ts";
import { useBridge, useClient } from "../bridge/useBridge.ts";
import { formatBytes } from "../bridge/format.ts";

const STATUS: Record<Status, string> = {
  idle: "Offline",
  connecting: "Connecting…",
  open: "Connected",
  reconnecting: "Reconnecting…",
  closed: "Disconnected",
};

export function Header({ address, onAddress }: { address: string; onAddress: (value: string) => void }) {
  const client = useClient();
  const status = useBridge((s) => s.status);
  const server = useBridge((s) => s.server);
  const seq = useBridge((s) => s.seq);
  const received = useBridge((s) => s.received);
  const [draft, setDraft] = useState(address);
  const live = status === "open";

  return (
    <header className="topbar">
      <div className="brand">
        <h1>Bridge v2</h1>
        <span className="muted">test client for protocol 0.1</span>
      </div>

      <form
        className="address"
        onSubmit={(e) => {
          e.preventDefault();
          const value = draft.trim().replace(/^wss?:\/\//, "").replace(/\/.*$/, "");
          if (value) onAddress(value);
          setDraft(value || address);
        }}
      >
        <label htmlFor="address" className="muted">
          ws://
        </label>
        <input
          id="address"
          className="input mono"
          value={draft}
          spellCheck={false}
          onChange={(e) => setDraft(e.target.value)}
          aria-label="Bridge address (host:port)"
        />
        {draft.trim() !== address && <button className="btn">Apply</button>}
      </form>

      <div className={`status status-${status}`} role="status">
        <span className="dot" aria-hidden />
        {STATUS[status]}
      </div>

      {live ? (
        <button className="btn" onClick={() => client.disconnect()}>
          Disconnect
        </button>
      ) : (
        <button className="btn primary" onClick={() => client.connect()} disabled={status === "connecting"}>
          Connect
        </button>
      )}

      <dl className="meters">
        <div>
          <dt>server</dt>
          <dd className="mono">{server ?? "—"}</dd>
        </div>
        <div>
          <dt>seq</dt>
          <dd className="mono">{seq ?? "—"}</dd>
        </div>
        <div>
          <dt>state / changes</dt>
          <dd className="mono">
            {received.states} / {received.changes}
          </dd>
        </div>
        <div>
          <dt>received</dt>
          <dd className="mono">{formatBytes(received.bytes)}</dd>
        </div>
      </dl>
    </header>
  );
}
