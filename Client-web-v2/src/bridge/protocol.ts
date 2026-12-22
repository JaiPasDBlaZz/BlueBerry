// The bridge's WebSocket protocol 0.1 (see docs/API.md § WebSocket protocol).

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type Params = Record<string, Json>;

// --- client -> server ----------------------------------------------------

export interface WatchRequest {
  type: "watch";
  id: string;
  paths: string[];
}

export interface CommandRequest {
  type: "command";
  id: string;
  op: string;
  params: Params;
}

export type ClientMessage = WatchRequest | CommandRequest;

// --- server -> client ----------------------------------------------------

export interface WelcomeMessage {
  type: "welcome";
  protocol_version: string;
  server: string;
}

export interface ResultMessage {
  type: "result";
  id: Json;
  op?: string;
  status: "ok" | "error";
  code: number;
  result?: Json;
  error?: string;
}

export interface StateMessage {
  type: "state";
  seq: number;
  values: Record<string, Json>;
}

export interface ChangesMessage {
  type: "changes";
  seq: number;
  values: Record<string, Json>;
}

export interface ErrorMessage {
  type: "error";
  id?: Json;
  error: string;
}

export type ServerMessage = WelcomeMessage | ResultMessage | StateMessage | ChangesMessage | ErrorMessage;

export function parseServerMessage(raw: string): ServerMessage | null {
  try {
    const msg: unknown = JSON.parse(raw);
    if (typeof msg === "object" && msg !== null && "type" in msg) return msg as ServerMessage;
  } catch {
    /* unreadable message: ignored */
  }
  return null;
}

// Server limits (core/paths.py).
export const MAX_WATCH_PATHS = 256;
export const MAX_PATH_LENGTH = 512;
