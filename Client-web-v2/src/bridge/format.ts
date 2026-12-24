import type { Json } from "./protocol.ts";

/** Short, readable value for a cell (compact JSON beyond scalars). */
export function formatValue(value: Json): string {
  if (value === null) return "null";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : trimFloat(value);
  if (typeof value === "string") return value;
  if (typeof value === "boolean") return String(value);
  if (isRef(value)) return `${value.type} ${value.name ?? ""}`.trim();
  if (Array.isArray(value) && value.every((v) => typeof v === "number")) {
    return `(${value.map((v) => (Number.isInteger(v) ? String(v) : trimFloat(v))).join(", ")})`;
  }
  return JSON.stringify(value);
}

/** Struct/ID reference returned by the bridge: {type, name?, path}. */
export function isRef(value: Json): value is { type: string; name?: string; path: string } {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    typeof value.type === "string" &&
    typeof value.path === "string"
  );
}

function trimFloat(n: number): string {
  return n.toFixed(4).replace(/\.?0+$/, "") || "0";
}

export function formatMs(ms: number): string {
  return ms < 10 ? `${ms.toFixed(2)} ms` : `${ms.toFixed(1)} ms`;
}

export function formatAge(at: number, now: number): string {
  const s = Math.max(0, Math.round((now - at) / 1000));
  if (s < 2) return "just now";
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  return `${Math.round(s / 3600)} h`;
}

export function formatBytes(n: number): string {
  return n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KiB` : `${(n / 1048576).toFixed(1)} MiB`;
}
