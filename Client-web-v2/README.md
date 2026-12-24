# Web client

Web page to try [BlueBerry](../README.md) by hand, over its
[WebSocket protocol](../docs/API.md#websocket-protocol). A single page, three areas:

- **Watched values** — bpy data paths written as in Python in Blender
  (`active_object.location[2]`, `bpy.data.objects["Cube"].hide_viewport`,
  `area.ui_type` for the editor under the mouse…). Ready-made sets (Sculpt, Object, View, Grease Pencil,
  Scene). The table only follows the deltas (`changes`); a value that changes lights up.
- **Commands** — quick actions (mode, brush size/strength, frame, undo), free sending
  of an op with its params (ops suggested from `GET /capabilities`), reply and
  measured round trip, history. **Bench**: N chained `property.get` (median, p95…).
- **Messages** — raw messages received and sent, expandable, with pause.

Automatic reconnection; the watched paths are replayed on every connection.
Light or dark theme depending on the system.

## Run

```bash
npm install
npm run dev        # http://localhost:5173
```

The bridge allows no web page by default. Add the origin of this page, `http://localhost:5173`, to
the add-on's “Allowed web origins” preference (Preferences ▸ Add-ons ▸ Advanced), then restart the
server (**Network ▸ Restart**). From any other origin, the bridge replies 403.

The bridge address (`localhost:17112` by default) is set in the top bar.

### Without touching the open Blender

```bash
python ../tools/serve_blender.py   # port 17190
```

This test bridge already allows `http://localhost:5173`.

Then set `127.0.0.1:17190` as the address. Ctrl+C to stop.

## Code

```
src/bridge/protocol.ts       WebSocket messages (types)
src/bridge/BridgeClient.ts   WS client without React: connection, watch, commands, state
src/bridge/useBridge.ts      React binding (useSyncExternalStore)
src/bridge/format.ts         Value formatting
src/ui/                      Top bar and panels
```

`BridgeClient` does not depend on React: it is tested on its own (`npm test`) and reusable
as is in another client (plugin, script).

```bash
npm test           # client tests (vitest)
npm run build      # TypeScript check + build
```
