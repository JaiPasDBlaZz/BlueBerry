import { useEffect, useMemo } from "react";
import { BridgeClient } from "./bridge/BridgeClient.ts";
import { BridgeContext } from "./bridge/useBridge.ts";
import { DEFAULT_ADDRESS, loadInitialPaths, savePaths, usePersisted } from "./settings.ts";
import { Header } from "./ui/Header.tsx";
import { WatchPanel } from "./ui/WatchPanel.tsx";
import { CommandPanel } from "./ui/CommandPanel.tsx";
import { BenchPanel } from "./ui/BenchPanel.tsx";
import { WirePanel } from "./ui/WirePanel.tsx";

export function App() {
  const [address, setAddress] = usePersisted("address", DEFAULT_ADDRESS);

  // One client per address: changing the address closes the old socket.
  const client = useMemo(
    () => new BridgeClient({ url: `ws://${address}`, paths: loadInitialPaths() }),
    [address]
  );

  useEffect(() => {
    let paths = client.getState().paths;
    const unsubscribe = client.subscribe(() => {
      const next = client.getState().paths;
      if (next !== paths) savePaths((paths = next));
    });
    client.connect();
    return () => {
      unsubscribe();
      client.disconnect();
    };
  }, [client]);

  return (
    <BridgeContext.Provider value={client}>
      <div className="app">
        <Header address={address} onAddress={setAddress} />
        <main className="layout">
          <WatchPanel />
          <div className="column">
            <CommandPanel address={address} />
            <BenchPanel />
          </div>
          <WirePanel />
        </main>
      </div>
    </BridgeContext.Provider>
  );
}
