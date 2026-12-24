import { useEffect, useState } from "react";

// Settings persisted in localStorage, prefixed so they do not clash with the old client.
const PREFIX = "bcb2.";

function load<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(PREFIX + key);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}

export function usePersisted<T>(key: string, fallback: T): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(() => load(key, fallback));
  useEffect(() => {
    try {
      localStorage.setItem(PREFIX + key, JSON.stringify(value));
    } catch {
      /* storage unavailable: setting not persisted */
    }
  }, [key, value]);
  return [value, setValue];
}

export const DEFAULT_ADDRESS = "localhost:17112";

export const DEFAULT_PATHS = [
  "mode",
  "active_object.name",
  "scene.frame_current",
  "area.ui_type",
  "workspace.tools.from_space_view3d_mode(mode).idname",
  "tool_settings.sculpt.unified_paint_settings.size",
  "tool_settings.sculpt.brush.strength",
  "space_data.shading.type",
];

export function loadInitialPaths(): string[] {
  // The `bcb.*` pseudo-paths of the first versions no longer exist: everything is bpy.
  const saved = load("paths", DEFAULT_PATHS).filter((p) => !p.startsWith("bcb."));
  return saved.length ? saved : DEFAULT_PATHS;
}

export function savePaths(paths: readonly string[]): void {
  try {
    localStorage.setItem(PREFIX + "paths", JSON.stringify(paths));
  } catch {
    /* same */
  }
}
