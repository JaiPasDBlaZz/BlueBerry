import { useState } from "react";
import { useWire } from "../bridge/useBridge.ts";
import { Panel } from "./Panel.tsx";

const LIMIT = 300;

function pretty(raw: string): string {
  try {
    return JSON.stringify(JSON.parse(raw), null, 2);
  } catch {
    return raw;
  }
}

function kind(raw: string): string {
  const match = /"type"\s*:\s*"([a-z_]+)"/.exec(raw);
  return match ? match[1] : "?";
}

export function WirePanel() {
  const [paused, setPaused] = useState(false);
  const [showOut, setShowOut] = useState(true);
  const { events, clear } = useWire(LIMIT, paused);
  const shown = showOut ? events : events.filter((e) => e.dir === "in");

  return (
    <Panel
      title="Messages"
      className="wire"
      aside={
        <>
          <label className="toggle">
            <input type="checkbox" checked={showOut} onChange={(e) => setShowOut(e.target.checked)} />
            sent
          </label>
          <button className="btn small" onClick={() => setPaused(!paused)} aria-pressed={paused}>
            {paused ? "Resume" : "Pause"}
          </button>
          <button className="btn small" onClick={clear}>
            Clear
          </button>
        </>
      }
    >
      {shown.length === 0 ? (
        <p className="empty">No messages.</p>
      ) : (
        <ol className="messages">
          {shown.map((e) => (
            <li key={e.id} className={e.dir}>
              <details>
                <summary>
                  <span className="arrow" aria-label={e.dir === "in" ? "received" : "sent"}>
                    {e.dir === "in" ? "↓" : "↑"}
                  </span>
                  <span className="kind mono">{kind(e.raw)}</span>
                  <span className="mono preview">{e.raw}</span>
                  <time className="muted small mono">{new Date(e.at).toLocaleTimeString()}</time>
                </summary>
                <pre className="mono">{pretty(e.raw)}</pre>
              </details>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}
