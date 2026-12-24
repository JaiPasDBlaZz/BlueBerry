import { createContext, useCallback, useContext, useEffect, useState, useSyncExternalStore } from "react";
import type { BridgeClient, BridgeState, WireEvent } from "./BridgeClient.ts";

export const BridgeContext = createContext<BridgeClient | null>(null);

export function useClient(): BridgeClient {
  const client = useContext(BridgeContext);
  if (!client) throw new Error("useClient: missing <BridgeContext.Provider>");
  return client;
}

/** A slice of the client state; re-renders only when it changes (=== comparison). */
export function useBridge<T>(select: (state: BridgeState) => T): T {
  const client = useClient();
  return useSyncExternalStore(client.subscribe, () => select(client.getState()));
}

export interface LoggedWireEvent extends WireEvent {
  id: number;
}

let WIRE_ID = 0;

/** Last raw messages exchanged, most recent first. */
export function useWire(limit: number, paused: boolean): { events: LoggedWireEvent[]; clear: () => void } {
  const client = useClient();
  const [events, setEvents] = useState<LoggedWireEvent[]>([]);
  useEffect(() => {
    if (paused) return;
    return client.onWire((event) => setEvents((list) => [{ ...event, id: ++WIRE_ID }, ...list].slice(0, limit)));
  }, [client, limit, paused]);
  const clear = useCallback(() => setEvents([]), []);
  return { events, clear };
}
