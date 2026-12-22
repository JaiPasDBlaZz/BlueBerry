import { useRef, useState } from "react";
import { useBridge, useClient } from "../bridge/useBridge.ts";
import { formatMs } from "../bridge/format.ts";
import { Panel } from "./Panel.tsx";

interface Result {
  count: number;
  failed: number;
  min: number;
  median: number;
  p95: number;
  max: number;
}

function summarize(times: number[], failed: number): Result {
  const sorted = [...times].sort((a, b) => a - b);
  const at = (q: number) => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? 0;
  return {
    count: times.length + failed,
    failed,
    min: sorted[0] ?? 0,
    median: at(0.5),
    p95: at(0.95),
    max: sorted[sorted.length - 1] ?? 0,
  };
}

// Chained `property.get` commands: each one waits for the previous one, like a key
// press. Measures the full round trip, Blender's main thread included.
export function BenchPanel() {
  const client = useClient();
  const live = useBridge((s) => s.status === "open");
  const [count, setCount] = useState(100);
  const [path, setPath] = useState("mode");
  const [done, setDone] = useState<number | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const stop = useRef(false);

  const run = async () => {
    stop.current = false;
    setResult(null);
    const times: number[] = [];
    let failed = 0;
    for (let i = 0; i < count && !stop.current; i++) {
      const reply = await client.command("property.get", { path });
      if (reply.ok) times.push(reply.rtt);
      else failed += 1;
      if (i % 10 === 0) setDone(i);
    }
    setDone(null);
    setResult(summarize(times, failed));
  };

  const running = done !== null;

  return (
    <Panel title="Bench" className="bench">
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          if (running) stop.current = true;
          else void run();
        }}
      >
        <label className="field inline">
          <span>N</span>
          <input
            className="input mono narrow"
            type="number"
            min={1}
            max={2000}
            value={count}
            onChange={(e) => setCount(Math.min(2000, Math.max(1, Number(e.target.value) || 1)))}
          />
        </label>
        <label className="field inline grow">
          <span>property.get</span>
          <input className="input mono" value={path} spellCheck={false} onChange={(e) => setPath(e.target.value)} />
        </label>
        <button className="btn primary" disabled={!live && !running}>
          {running ? `Stop (${done}/${count})` : "Run"}
        </button>
      </form>
      {result && (
        <dl className="stats">
          {(
            [
              ["median", result.median],
              ["p95", result.p95],
              ["min", result.min],
              ["max", result.max],
            ] as const
          ).map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd className="mono">{formatMs(value)}</dd>
            </div>
          ))}
          <div>
            <dt>failures</dt>
            <dd className={`mono ${result.failed ? "error" : ""}`}>
              {result.failed} / {result.count}
            </dd>
          </div>
        </dl>
      )}
    </Panel>
  );
}
