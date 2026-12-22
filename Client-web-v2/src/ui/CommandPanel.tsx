import { useEffect, useState } from "react";
import type { Reply } from "../bridge/BridgeClient.ts";
import { useBridge, useClient } from "../bridge/useBridge.ts";
import { formatMs } from "../bridge/format.ts";
import type { Params } from "../bridge/protocol.ts";
import { Panel } from "./Panel.tsx";

interface Quick {
  label: string;
  op: string;
  params: Params;
}

const QUICK: { group: string; actions: Quick[] }[] = [
  {
    group: "Mode",
    actions: [
      { label: "Object", op: "mode.set", params: { mode: "OBJECT" } },
      { label: "Edit", op: "mode.set", params: { mode: "EDIT" } },
      { label: "Sculpt", op: "mode.set", params: { mode: "SCULPT" } },
    ],
  },
  {
    group: "Sculpt",
    actions: [
      { label: "Size −10", op: "property.adjust", params: { path: "tool_settings.sculpt.unified_paint_settings.size", delta: -10 } },
      { label: "Size +10", op: "property.adjust", params: { path: "tool_settings.sculpt.unified_paint_settings.size", delta: 10 } },
      { label: "Strength ×0.9", op: "property.adjust", params: { path: "tool_settings.sculpt.brush.strength", factor: 0.9 } },
      { label: "Strength ×1.1", op: "property.adjust", params: { path: "tool_settings.sculpt.brush.strength", factor: 1.1 } },
    ],
  },
  {
    group: "Scene",
    actions: [
      { label: "Frame −1", op: "property.adjust", params: { path: "scene.frame_current", delta: -1 } },
      { label: "Frame +1", op: "property.adjust", params: { path: "scene.frame_current", delta: 1 } },
      { label: "Undo", op: "operator.run", params: { idname: "ed.undo", execute: true } },
    ],
  },
];

interface HistoryItem {
  id: number;
  op: string;
  params: Params;
  reply: Reply;
}

let HISTORY_ID = 0;

/** Invocable ops announced by GET /capabilities (for autocompletion). */
function useOps(address: string, live: boolean): string[] {
  const [ops, setOps] = useState<string[]>([]);
  useEffect(() => {
    if (!live) return;
    const abort = new AbortController();
    fetch(`http://${address}/capabilities`, { signal: abort.signal })
      .then((r) => r.json() as Promise<{ result?: { ops?: string[] } }>)
      .then((body) => setOps(body.result?.ops ?? []))
      .catch(() => undefined);
    return () => abort.abort();
  }, [address, live]);
  return ops;
}

export function CommandPanel({ address }: { address: string }) {
  const client = useClient();
  const live = useBridge((s) => s.status === "open");
  const ops = useOps(address, live);
  const [op, setOp] = useState("property.get");
  const [params, setParams] = useState('{ "path": "area.ui_type" }');
  const [parseError, setParseError] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryItem[]>([]);

  const run = async (name: string, p: Params) => {
    const reply = await client.command(name, p);
    setHistory((list) => [{ id: ++HISTORY_ID, op: name, params: p, reply }, ...list].slice(0, 20));
  };

  const submit = () => {
    let parsed: unknown;
    try {
      parsed = params.trim() ? JSON.parse(params) : {};
    } catch {
      return setParseError("params: invalid JSON");
    }
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return setParseError("params: JSON object expected");
    }
    setParseError(null);
    void run(op.trim(), parsed as Params);
  };

  const last = history[0];

  return (
    <Panel title="Commands" className="commands">
      <div className="quick">
        {QUICK.map(({ group, actions }) => (
          <div className="row" key={group} role="group" aria-label={group}>
            <span className="muted quick-label">{group}</span>
            {actions.map((a) => (
              <button
                key={a.label}
                className="chip"
                disabled={!live}
                title={`${a.op} ${JSON.stringify(a.params)}`}
                onClick={() => void run(a.op, a.params)}
              >
                {a.label}
              </button>
            ))}
          </div>
        ))}
      </div>

      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <label className="field">
          <span>op</span>
          <input
            className="input mono"
            list="ops"
            value={op}
            spellCheck={false}
            onChange={(e) => setOp(e.target.value)}
          />
          <datalist id="ops">
            {ops.map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
        </label>
        <label className="field">
          <span>params (JSON)</span>
          <textarea
            className="input mono"
            rows={3}
            value={params}
            spellCheck={false}
            onChange={(e) => setParams(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                submit();
              }
            }}
          />
        </label>
        <div className="row">
          <button className="btn primary" disabled={!live || !op.trim()}>
            Send
          </button>
          <span className="muted small">Ctrl+Enter</span>
          {parseError && <span className="error">{parseError}</span>}
        </div>
      </form>

      {last && (
        <div className={`reply ${last.reply.ok ? "ok" : "ko"}`} aria-live="polite">
          <div className="row">
            <strong className="mono">{last.op}</strong>
            <span className={`code ${last.reply.ok ? "ok" : "ko"}`}>{last.reply.code || "—"}</span>
            <span className="muted mono small">{formatMs(last.reply.rtt)}</span>
          </div>
          <pre className="mono">
            {last.reply.ok ? JSON.stringify(last.reply.result, null, 2) : last.reply.error}
          </pre>
        </div>
      )}

      {history.length > 1 && (
        <details className="history">
          <summary className="muted">History ({history.length})</summary>
          <ol>
            {history.map((h) => (
              <li key={h.id}>
                <button
                  className="history-item"
                  title="Load back into the form"
                  onClick={() => {
                    setOp(h.op);
                    setParams(JSON.stringify(h.params));
                  }}
                >
                  <span className={`code ${h.reply.ok ? "ok" : "ko"}`}>{h.reply.code || "—"}</span>
                  <span className="mono">{h.op}</span>
                  <span className="muted mono small">{formatMs(h.reply.rtt)}</span>
                </button>
              </li>
            ))}
          </ol>
        </details>
      )}
    </Panel>
  );
}
