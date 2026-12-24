import { useEffect, useState } from "react";
import { useBridge, useClient } from "../bridge/useBridge.ts";
import { formatAge, formatValue, isRef } from "../bridge/format.ts";
import { MAX_PATH_LENGTH, MAX_WATCH_PATHS } from "../bridge/protocol.ts";
import { DEFAULT_PATHS } from "../settings.ts";
import { Panel } from "./Panel.tsx";

// Path sets: only bpy expressions, as in the Python console.
const PRESETS: Record<string, string[]> = {
  Default: DEFAULT_PATHS,
  Sculpt: [
    "mode",
    "tool_settings.sculpt.brush.name",
    "tool_settings.sculpt.brush.use_unified_size",
    "tool_settings.sculpt.unified_paint_settings.size",
    "tool_settings.sculpt.brush.size",
    "tool_settings.sculpt.brush.use_unified_strength",
    "tool_settings.sculpt.unified_paint_settings.strength",
    "tool_settings.sculpt.brush.strength",
    "tool_settings.sculpt.use_symmetry_x",
    "tool_settings.sculpt.use_symmetry_y",
    "tool_settings.sculpt.use_symmetry_z",
  ],
  Object: [
    "active_object.name",
    "active_object.type",
    "active_object.location",
    "active_object.rotation_euler",
    "active_object.scale",
    "active_object.active_material",
    "selected_objects",
  ],
  View: ["area.ui_type", "workspace.tools.from_space_view3d_mode(mode).idname", "space_data.shading.type", "region_data.view_perspective", "space_data.overlay.show_overlays"],
  "Grease Pencil": [
    "mode",
    "active_object.data.layers.active.name",
    "active_object.data.layers.active.opacity",
    "tool_settings.gpencil_paint.brush.name",
    "tool_settings.gpencil_paint.brush.size",
  ],
  Scene: ["scene.name", "scene.frame_current", "scene.frame_start", "scene.frame_end", "scene.render.fps"],
};

const SUGGESTIONS = [...new Set(Object.values(PRESETS).flat())].sort();

function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}

export function WatchPanel() {
  const client = useClient();
  const paths = useBridge((s) => s.paths);
  const values = useBridge((s) => s.values);
  const live = useBridge((s) => s.status === "open");
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);
  const now = useNow(1000);

  const apply = async (next: string[]) => {
    const reply = await client.watch(next);
    setError(reply.ok || reply.code === 0 ? null : reply.error);
  };

  const add = () => {
    const path = draft.trim();
    if (!path) return;
    if (path.length > MAX_PATH_LENGTH) return setError(`path longer than ${MAX_PATH_LENGTH} characters`);
    if (paths.length >= MAX_WATCH_PATHS) return setError(`${MAX_WATCH_PATHS} paths at most`);
    setDraft("");
    void apply([...paths, path]);
  };

  return (
    <Panel
      title="Watched values"
      className="watch"
      aside={<span className="muted">{paths.length} path{paths.length === 1 ? "" : "s"}</span>}
    >
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          add();
        }}
      >
        <input
          className="input mono grow"
          list="path-suggestions"
          value={draft}
          spellCheck={false}
          placeholder='active_object.location[2] · bpy.data.objects["Cube"].hide_viewport'
          onChange={(e) => setDraft(e.target.value)}
          aria-label="Data path to watch"
        />
        <datalist id="path-suggestions">
          {SUGGESTIONS.map((p) => (
            <option key={p} value={p} />
          ))}
        </datalist>
        <button className="btn primary" disabled={!draft.trim()}>
          Watch
        </button>
      </form>

      <div className="row presets" role="group" aria-label="Replace with a path set">
        <span className="muted">Sets:</span>
        {Object.entries(PRESETS).map(([name, list]) => (
          <button key={name} className="chip" onClick={() => void apply(list)}>
            {name}
          </button>
        ))}
        {paths.length > 0 && (
          <button className="chip ghost" onClick={() => void apply([])}>
            Remove all
          </button>
        )}
      </div>

      {error && <p className="error">{error}</p>}

      {paths.length === 0 ? (
        <p className="empty">No watched path. Add a bpy data path, or pick a set.</p>
      ) : (
        <table className="values">
          <thead>
            <tr>
              <th scope="col">Path</th>
              <th scope="col">Value</th>
              <th scope="col" className="num">
                Changed
              </th>
              <th scope="col">
                <span className="sr-only">Remove</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {paths.map((path) => {
              const entry = values[path];
              return (
                <tr key={path}>
                  <th scope="row" className="mono path">
                    {path}
                  </th>
                  {entry === undefined ? (
                    <td className="mono muted">{live ? "…" : "—"}</td>
                  ) : (
                    <td
                      key={entry.changedAt}
                      className={`mono value ${entry.value === null ? "null" : ""} ${entry.changes ? "flash" : ""}`}
                      title={isRef(entry.value) ? entry.value.path : JSON.stringify(entry.value)}
                    >
                      {formatValue(entry.value)}
                    </td>
                  )}
                  <td className="num muted small">
                    {entry && entry.changes > 0 ? `${formatAge(entry.changedAt, now)} · ${entry.changes}×` : ""}
                  </td>
                  <td className="num">
                    <button
                      className="icon"
                      aria-label={`Stop watching ${path}`}
                      onClick={() => void apply(paths.filter((p) => p !== path))}
                    >
                      ×
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      <p className="hint muted">
        Paths written as in Python in Blender, relative to <code>bpy.context</code>. Also{" "}
        <code>bpy.data.…</code>. <code>area.…</code> = area under the mouse. <code>null</code> = unresolvable in the current context.
      </p>
    </Panel>
  );
}
