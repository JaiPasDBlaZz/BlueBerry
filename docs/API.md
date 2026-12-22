# API reference

Everything a client needs to read Blender and to follow it live. The add-on exposes **a single listener**
(`localhost:17112` by default) that serves both the **WebSocket** (values watched live, commands)
and the **HTTP endpoints** (reads on demand, commands). An `Upgrade: websocket` header opens a
WebSocket, any other request is handled as HTTP.

- Control (`POST /command` and every `op`): see [COMMANDS.md](COMMANDS.md).
- Internal architecture (threads, flows): see [ARCHITECTURE.md](ARCHITECTURE.md).

> ⚠️ No authentication: any local program that reaches the port has full access.
> See [README § Security](../README.md#security).

---

## Contents

- [Names: bpy or bridge](#names-bpy-or-bridge)
- [WebSocket protocol](#websocket-protocol)
  - [Data paths](#data-paths)
  - [Hovered editor, active tool, effective brush](#hovered-editor-active-tool-effective-brush)
  - [Add to deck](#add-to-deck)
  - [Profiles in the Elgato app](#profiles-in-the-elgato-app)
  - [Decks and pages chosen in Blender](#decks-and-pages-chosen-in-blender)
  - [Right-click menus](#right-click-menus)
  - [Heartbeat](#heartbeat)
  - [Framing](#framing)
- [HTTP endpoints](#http-endpoints)
  - [Response envelope](#response-envelope)
  - [GET /paths](#get-paths)
  - [GET /brushes](#get-brushes)
  - [GET /brushes/preview](#get-brushespreview)
  - [GET /brush-previews](#get-brush-previews)
  - [GET /objects](#get-objects)
  - [GET /modes](#get-modes)
  - [GET /capabilities](#get-capabilities)
  - [GET /menus](#get-menus)
  - [GET /ops](#get-ops)
  - [GET /radial-controls](#get-radial-controls)
  - [GET /keymap](#get-keymap)
  - [GET /editors](#get-editors)
  - [POST /command](#post-command)
  - [Access guard (web pages)](#access-guard-web-pages)
  - [OPTIONS (CORS)](#options-cors)

---

## Names: bpy or bridge

The bridge does not rename anything that already has a name in `bpy`. What you read in Blender's
Python documentation is what you send and receive.

**Exactly as in bpy**

| What | Example |
|---|---|
| Data paths (`watch`, `/paths`, `property.*`) | `tool_settings.sculpt.brush.size` |
| Current mode: `bpy.context.mode` | `EDIT_MESH`, `PAINT_VERTEX` |
| Mode to switch to: `bpy.ops.object.mode_set` | `EDIT`, `VERTEX_PAINT` |
| Operators and their arguments | `mesh.bevel`, `{"segments": 3}` |
| Menus (`bl_idname`) and tools | `VIEW3D_MT_object`, `builtin.move` |
| Editors: `Area.ui_type` | `VIEW_3D`, `ShaderNodeTree` |
| Shortcuts: fields of `bpy.types.KeyMapItem` | `type`, `value`, `ctrl`, `oskey` |
| Brush references: arguments of `brush.asset_activate` | `asset_library_type`, `relative_asset_identifier` |

Blender itself has two vocabularies for modes: `GET /modes` gives the conversion.

**Specific to the bridge**

| What | Example |
|---|---|
| Command names (`op`) and endpoint paths | `mode.set`, `query.brushes`, `/radial-controls` |
| Envelope and message fields | `status`, `code`, `result`, `type`, `seq` |
| Fields added to lists | `source`, `activatable`, `shortcut`, `command`, `available` |
| Radial control names | `size`, `strength`, `weight`, `angle`, `mask_angle` |
| Kinds of “Add to deck” content | `operator`, `tool`, `brush_asset`, `property`, `menu`, `material`, `object`, `node_group` |

---

## WebSocket protocol

`ws://localhost:17112/` — version 0.1, **bidirectional**: the client picks
the values it observes (bpy data paths, written as in Python inside
Blender), receives only what changes, and sends its commands over the same
connection. No subprotocol; parameters in the address are ignored.

Compact JSON messages, no envelope: each message carries a `type`.

**Server → client**

| `type` | Fields | When |
|--------|--------|------|
| `welcome` | `protocol_version: "0.1"`, `api_version`, `server` | On connection. |
| `result` | `id`, `op`, `status`, `code`, `result` \| `error` | Reply to a `watch`, a `command` or a `deck_slots`, same envelope as HTTP (without `api_version`). |
| `state` | `seq`, `values: {path: value}` | After each `watch`: full values of the observed paths. |
| `changes` | `seq`, `values: {path: value}` | Afterwards: **only** the paths whose value changed. |
| `deck_add` | `id`, `slot`, `kind`, `label`, `icon`?, `payload` | "Add to deck" from Blender: see [Add to deck](#add-to-deck). |
| `profile_install` | `id`, `file`, `pages` | To a Stream Deck plugin: see [Profiles in the Elgato app](#profiles-in-the-elgato-app). |
| `plugin_settings` | `id`, `set`? | To a Stream Deck plugin: see [Decks and pages chosen in Blender](#decks-and-pages-chosen-in-blender). |
| `error` | `id`?, `error` | Unreadable message or unknown `type`. |

**Client → server**

```json
{ "type": "watch", "id": 1, "paths": ["mode", "tool_settings.sculpt.brush.size", "area.ui_type"] }
{ "type": "command", "id": "a7", "op": "mode.set", "params": { "mode": "SCULPT" } }
```

- `watch` **replaces** the observed list (≤ 256 paths, 512 characters each); the
  server replies `result` then sends a full `state`. `paths: []` stops the stream.
- `command` accepts every op of [COMMANDS.md](COMMANDS.md). The `result` (same
  `id`) is **always sent before** the `changes` the command caused: the client
  can apply the reply then the new state, in order.
- `seq` increases per connection. States are **coalesced**: a slow client
  directly receives the latest state, never a queue of stale states, and does not slow
  down the other clients.
- A path that cannot be resolved in the current context (no active object…) is `null`.
- A command that has not started within 5 s receives a `503` and **is never executed**
  afterwards. Once started, it has no time limit.
- A Stream Deck plugin also sends `deck_slots`, and `result` to answer a `deck_add`, a
  `profile_install` or a `plugin_settings`: see [Add to deck](#add-to-deck) and the two sections
  after it.

### Data paths

A path is written exactly as in Python inside Blender, relative to `bpy.context`:

| Path | Reads |
|------|-------|
| `mode` | `bpy.context.mode` |
| `bpy.context.scene.frame_current` | the `bpy.context.` prefix is optional |
| `active_object.modifiers["Subdivision"].levels` | collection key |
| `active_object.location[2]` | array index |
| `bpy.data.objects["Cube"].location` | `bpy.data` root |
| `space_data.shading.type` | view **under the mouse** (or the first 3D View) |
| `active_object.data.layers.active.name` | active layer of a Grease Pencil (v3) |
| `tool_settings.gpencil_paint.brush.size` | GP draw brush (`null` outside Draw mode: no brush) |
| `area.ui_type` | editor **under the mouse** (`VIEW_3D`, `GeometryNodeTree`, `DOPESHEET`…) |
| `workspace.tools.from_space_view3d_mode(mode).idname` | active tool of the 3D View |

Members that depend on the area (`space_data`, `region_data`, `area`, `region`) are read
in the editor under the mouse: outside an area, Blender would return `None`. Values:
vectors/colors/matrices → lists, enum flags → sorted lists, structs and IDs →
`{"type": "Object", "name": "Cube", "path": "bpy.data.objects['Cube']"}`.

### Hovered editor, active tool, effective brush

No custom names: every path is the bpy expression you would type in Blender's Python
console, minus `bpy.context.`.

| Need | bpy path |
|------|----------|
| Editor under the mouse | `area.ui_type` (and `area.type`): the hovered area is the `bpy.context.area` of the read, as for a shortcut. Labels: [GET /editors](#get-editors). |
| Active tool of the 3D View | `workspace.tools.from_space_view3d_mode(mode).idname`. The only function call allowed in a path (read only: always `create=False`, `create=True` refused); arguments: literals or context paths (`mode`, `bpy.context.mode`). |
| Size / strength actually applied | Blender applies `tool_settings.<paint>.unified_paint_settings.size` if `tool_settings.<paint>.brush.use_unified_size` is true, otherwise `tool_settings.<paint>.brush.size` (same for `strength` / `use_unified_strength`). `<paint>` depends on `mode`: `sculpt`, `gpencil_paint`, `vertex_paint`, `weight_paint`, `image_paint`… Observe all three paths and choose on the client side. |

### Add to deck

*The messages exist in both variants of the add-on; the Blender menus that send them are only in
the Stream Deck ready one.*

Blender pushes an action to a "Slot" key of the Stream Deck plugin (the Elgato
app does not let a plugin create a key: slots are placed once, and
Blender fills them).

**The plugin announces its slots** whenever they change (and on connection):

```json
{ "type": "deck_slots", "id": 3, "slots": [
  { "id": "ctx-1", "free": false, "label": "Bevel", "page": 1 },
  { "id": "ctx-2", "free": true, "deck": "Stream Deck XL" }
] }
```

`id`: stable identifier of the key on the plugin side; `free` required; `label`, `page` and
`deck` optional (≤ 200 slots). `deck` is the name of the slot's Stream Deck, sent only when several
are connected: Blender then groups the slots by deck. Reply `result` (`op: "deck_slots"`), `400` if
the list is invalid. Blender uses it for its "Add to deck ▸ Next free / slot X" submenu. On
disconnection, the client's slots disappear.

**Blender sends the content** to the plugin that owns the target (the named slot, otherwise the
most recent one that has a free slot):

```json
{ "type": "deck_add", "id": "d4", "slot": null, "kind": "operator", "label": "Bevel",
  "icon": "bevel", "payload": { "idname": "mesh.bevel", "args": { "segments": 3 } } }
```

| `kind` | `payload` |
|--------|-----------|
| `operator` | `idname`, `args`? (operator arguments) |
| `tool` | `idname` (`builtin.move`) |
| `brush_asset` | `asset_library_type`, `asset_library_identifier`, `relative_asset_identifier`, `name`?, `mode`? (as in `/brushes`), `preview`? (PNG data URL, added by Blender's menus) |
| `property` | `path` (bpy path, as in `watch`), `value`? (without a value: toggles a boolean) |
| `menu` | `idname` (`VIEW3D_MT_add`, opened by `wm.call_menu`) |
| `material`, `object`, `node_group` | `asset_library_type`, `asset_library_identifier`, `relative_asset_identifier`, `name`?: parameters of [`material.apply`, `object.add`, `node_group.add`](COMMANDS.md#materialapply) |

`slot: null` = next free. `label` is at most 64 characters long. The plugin **acknowledges** with a
`result` of the same `id`: `{ "type": "result", "id": "d4", "status": "ok", "code": 200, "result": { "slot": "ctx-2" } }`.

On the Blender side, the `bcb.deck_add` operator (`kind`, `label`, `icon`, `payload` as JSON,
`slot`) sends and waits for the acknowledgement (3 s); it reports clearly, without an exception:
`503` no plugin connected, `409` no free slot, `404` unknown slot,
`504` no reply.

### Profiles in the Elgato app

The Elgato app only lets a plugin switch the pages of its own profiles. To follow the Blender mode with
other pages, Blender sends the plugin a `.streamDeckProfile` file of the same computer and the numbers
of the pages to take from it:

```json
{ "type": "profile_install", "id": "d5", "file": "C:\\Users\\me\\Blender.streamDeckProfile", "pages": [0, 2] }
```

The plugin writes them in a profile of its own, its pages keeping the other numbers, shows it, and
acknowledges with `result: { "profile": "My Blender 1 XL", "pages": 2, "used_before": false }`
(`500` and `error` if it cannot). With OpenDeck, the add-on installs the pages itself.

### Decks and pages chosen in Blender

The add-on reads and changes the plugin's settings, to choose the Stream Decks that get the Blender
pages and the pages each one gets:

```json
{ "type": "plugin_settings", "id": "d6", "set": { "decks_off": [], "pages_off": { "<deck id>": [9, 10, 11] } } }
```

Without `set`, nothing changes. The plugin answers with its state:
`result: { "host": "elgato", "decks": [{ "id": "…", "name": "Stream Deck XL", "model": "XL", "on": true }], "globals": { … } }`.
A page in `pages_off` is never created nor shown on that deck: it keeps the page it shows.

### Right-click menus

**Right-click on a Blender button** (`UI_MT_button_context_menu`, the menu that holds "Add to Quick
Favorites"): "Add to deck ▸" sends what the button does.

| Button | Sent as |
|---|---|
| Toolbar tool (`wm.tool_set_by_id`) | `tool` |
| `wm.call_menu`, `wm.call_menu_pie` | `menu` |
| Asset Shelf brush (`brush.asset_activate`) | `brush_asset` |
| Node group of an Add menu (`node.add_group_asset`, `object.modifier_add_node_group`) | `node_group` |
| Name of a material, object or node group, or field that links to one | `material`, `object`, `node_group` (data-block of the open file) |
| Other operator | `operator`, with the properties set on the button |
| Property | `property`; a checkbox becomes a toggle |

The path of a property is relative to the context when possible (`space_data.…`, `tool_settings.…`,
`active_object.…`), otherwise it starts with `bpy.data`. A property that cannot be sent (read only,
link to a data-block…) shows the reason in the menu.

Blender does not tell which menu a menu button opens. On such a button, "Add a menu to the deck ▸"
lists the menus of the editor's header and their submenus, and "Search for a menu…" lists all menus.

**Right-click on an Asset Shelf brush** (`VIEW3D_MT_brush_context_menu`): "Add to deck ▸" sends the
active brush, which the right-click has just activated, as `brush_asset`.

**Right-click in the Asset Browser** (`ASSETBROWSER_MT_context_menu`): "Add to deck ▸" sends the active
asset if it is a material, an object, a node group or a brush. Nothing is shown for the other types
(worlds, collections, poses…), for an online asset and for a Geometry Nodes group that is
only a tool.

### Heartbeat

- The server sends a **WS `ping` control frame** (opcode `0x9`) every
  `heartbeat_interval` seconds (**10 s**). Standard WS clients (browsers,
  Node's `ws` lib, `websockets` in Python) answer it **automatically** with a
  `pong`: the client has nothing to code.
- If the client stays **silent for `2 × heartbeat_interval`** (20 s), the server
  closes the connection (close code `1000`).
- Any frame received from the client (pong, ping or text) resets the counter.

### Framing

Minimal RFC 6455 implementation (`transport/ws_framing.py`):

- Server frames: `FIN=1`, **unmasked**, text/ping/pong/close opcodes.
- Client frames: **masked** (unmasked by the server), ping/pong/text/close opcodes
  supported; a client `ping` receives a `pong` carrying the same payload.
- Messages are sent as **text** frames (opcode `0x1`), UTF-8 JSON payload.
- Fragmented messages are reassembled; a client message larger than **1 MiB**, or cut into more
  than 4096 fragments, closes the connection (close code `1009`).
- A client that stops reading is disconnected once **64 MiB** of messages are waiting for it.

---

## HTTP endpoints

Base: `http://localhost:17112`. All responses are `application/json`, except the
image of [GET /brushes/preview](#get-brushespreview).
**HTTP/1.1 keep-alive** connections (several requests per socket, closed after 30 s
of inactivity; `Connection: close` is still honored). Body limited to 1 MiB (`413`). CORS:
see [OPTIONS](#options-cors).

**All** JSON responses share the **same envelope** (see
[Response envelope](#response-envelope)): the client always reads `result`,
without case-by-case branching. They only differ by **freshness and source**:

- **Static** (`/modes`, `/editors`, `/capabilities`): served without touching `bpy`.
- **Live read** (`/paths`, `/brushes`, `/brushes/preview`, `/brush-previews`, `/objects`, `/menus`,
  `/ops`, `/radial-controls`, `/keymap`): re-read live on the Blender thread through the
  command queue (like `POST /command`), so always fresh (`503` if the Blender
  thread is unavailable).

An unknown route returns `404`.

### Response envelope

All endpoints return the **same body** (only a successful `GET /brushes/preview` differs):

```json
{ "status": "ok", "code": 200, "op": "query.menus", "api_version": "0.1", "result": { ... } }
```

— where `result` carries the payload described below for each endpoint, and `op`
identifies the equivalent op (`query.paths`, `query.brushes`, `query.objects`,
`query.modes`, …). On error:
`{ "status": "error", "code": 409, "op": "...", "api_version": "0.1", "error": "..." }`.

**`api_version`** is present on **every** JSON response (success and error alike). It
versions the HTTP surface (endpoints + envelope), independently of the WebSocket
`protocol_version`. The full list of what the bridge supports is under
[`GET /capabilities`](#get-capabilities).

| Code | Meaning |
|------|---------|
| `200` | Done. |
| `400` | Invalid request, unknown op, missing or refused parameter. |
| `403` | Web origin or `Host` not allowed ([access guard](#access-guard-web-pages)), or `script.run` while the user has not allowed scripts. |
| `404` | Unknown route, brush without a preview (`/brushes/preview`), or asset not found (`material.apply`, `object.add`, `node_group.add`). |
| `409` | Not possible in Blender's current state (mode, unavailable path, no open editor, menu without a window). |
| `413` | Body larger than 1 MiB. |
| `415` | `POST /command` without `Content-Type: application/json`. |
| `500` | The operator or the script failed, or unexpected error. |
| `503` | Server stopping, queue full, or Blender did not start the command within 5 s. |

### GET /paths

Reads a list of [data paths](#data-paths) at once (≡ the `query.paths` op). The
paths are separated by commas (encoded or not), so a path that contains a comma must go
through `query.paths`.

```bash
curl "http://localhost:17112/paths?paths=mode,scene.frame_current,tool_settings.sculpt.brush.size"
```

```json
{ "status": "ok", "code": 200, "op": "query.paths",
  "result": { "values": { "mode": "SCULPT", "scene.frame_current": 1, "tool_settings.sculpt.brush.size": 50 } } }
```

### GET /brushes

Lists **all** available brushes, sorted by `(mode, name)`.

```json
{
  "status": "ok", "code": 200, "op": "query.brushes",
  "result": {
    "count": 135,
    "brushes": [
      {
        "name": "Clay Strips",
        "mode": "SCULPT",
        "use_fake_user": false,
        "source": "essentials",
        "activatable": true,
        "asset_library_type": "ESSENTIALS",
        "asset_library_identifier": "",
        "relative_asset_identifier": "brushes/essentials_brushes-mesh_sculpt.blend/Brush/Clay Strips"
      }
    ]
  }
}
```

Sources (`source`): `essentials` (brushes shipped with Blender), `library` (the user's
asset libraries, Preferences > File Paths > Asset Libraries) and `local`
(brushes of the open file). A library brush carries `asset_library_type:
"CUSTOM"`, `asset_library_identifier` = library name and
`relative_asset_identifier` = path of the .blend relative to the library + `/Brush/<name>`.
Libraries are re-read only when one of their .blend files changes.

The `asset_library_type`, `asset_library_identifier` and `relative_asset_identifier` fields can be fed back as is
into `brush.activate` (see [COMMANDS.md](COMMANDS.md#brushactivate)).

The `mode` field is a **Blender object mode identifier** — the same vocabulary as
`mode.set`: `SCULPT`, `VERTEX_PAINT`, `WEIGHT_PAINT`, `TEXTURE_PAINT`, `SCULPT_CURVES`,
`PAINT_GREASE_PENCIL`, `SCULPT_GREASE_PENCIL`, `VERTEX_GREASE_PENCIL`,
`WEIGHT_GREASE_PENCIL` (or `UNKNOWN`). It is read from the flag Blender itself declares
for each mode (asset shelves `VIEW3D_AST_brush_*`: `use_paint_sculpt`,
`use_paint_grease_pencil`, `use_sculpt_grease_pencil`…), so the 4 Grease
Pencil sub-modes are distinct.

### GET /brushes/preview

Preview of **one** brush, as a 144 × 144 px PNG: the size of a Stream Deck key. The body is the
image itself (`Content-Type: image/png`), not the envelope.

| Parameter | Required | Description |
|-----------|----------|-------------|
| `asset_library_type` | yes | `ESSENTIALS`, `CUSTOM` or `LOCAL` |
| `relative_asset_identifier` | yes | As given by [`/brushes`](#get-brushes) |
| `asset_library_identifier` | no | Library name, for `CUSTOM`. Without it, every user library is searched and the first match is returned. |

Encode the values: a space is `%20` or `+`, and a `+` in a name is `%2B`.

```bash
curl -o clay.png "http://localhost:17112/brushes/preview?asset_library_type=ESSENTIALS&relative_asset_identifier=brushes/essentials_brushes-mesh_sculpt.blend/Brush/Clay%20Strips"
```

Errors use the usual [envelope](#response-envelope): `400` if a required parameter is missing or
`asset_library_type` is unknown, `404` if the brush does not exist or has no preview (show your own
icon then).

Previews of `ESSENTIALS` and `CUSTOM` brushes are cached until their .blend file changes. Those of
`LOCAL` brushes are read from the open file on each request. If no client is connected over
WebSocket and no command ran in the last 2 s, a request can wait up to 100 ms more before Blender
picks it up.

The `query.brush_preview` op gives the same image as a data URL
(see [COMMANDS.md](COMMANDS.md#querybrush_preview)).

### GET /brush-previews

Previews of the activatable brushes, as 96 px square PNGs (read live, ≡ the
`query.brush_previews` op). Optional `?mode=` parameter (same values as the `mode` field of
[`/brushes`](#get-brushes)); without it, the brushes of all modes.

```bash
curl "http://localhost:17112/brush-previews?mode=SCULPT"
```

```json
{
  "status": "ok", "code": 200, "op": "query.brush_previews",
  "result": {
    "size": 96,
    "previews": {
      "ESSENTIALS||brushes/essentials_brushes-mesh_sculpt.blend/Brush/Clay Strips": "data:image/png;base64,..."
    }
  }
}
```

Key: `<asset_library_type>|<asset_library_identifier>|<relative_asset_identifier>`, the three
fields of `/brushes` (`asset_library_identifier` is empty for the brushes shipped with Blender).
A brush without a preview is absent.

### GET /objects

Objects of the current view layer (read live), sorted by name (500 at most).

```json
{
  "status": "ok", "code": 200, "op": "query.objects",
  "result": {
    "count": 1,
    "objects": [{ "name": "Cube", "type": "MESH", "active": true }]
  }
}
```

### GET /modes

**Static** table of the modes (no `bpy`):

```json
{
  "status": "ok", "code": 200, "op": "query.modes",
  "result": {
    "modes": ["EDIT", "OBJECT", "PAINT_GREASE_PENCIL", "PARTICLE_EDIT", "POSE", "SCULPT",
              "SCULPT_CURVES", "SCULPT_GREASE_PENCIL", "TEXTURE_PAINT", "VERTEX_GREASE_PENCIL",
              "VERTEX_PAINT", "WEIGHT_GREASE_PENCIL", "WEIGHT_PAINT"],
    "context_to_mode": { "EDIT_MESH": "EDIT", "EDIT_GREASE_PENCIL": "EDIT",
                         "PAINT_VERTEX": "VERTEX_PAINT", "PAINT_GREASE_PENCIL": "PAINT_GREASE_PENCIL", ... },
    "brush_modes": { "SCULPT": "SCULPT", "VERTEX_PAINT": "VERTEX_PAINT",
                     "PAINT_GREASE_PENCIL": "PAINT_GREASE_PENCIL", ... }
  }
}
```

- `modes`: `mode_set` vocabulary — the `mode` enum of `bpy.ops.object.mode_set` (values
  accepted by `mode.set` / the `mode` field of commands).
- `context_to_mode`: converts the live `bpy.context.mode` value (e.g. `EDIT_MESH`) to
  the `mode_set` vocabulary (e.g. `EDIT`). **The 4 Grease Pencil v3 modes carry the same
  identifier on both sides** (`PAINT_GREASE_PENCIL`…); only GP edit
  (`EDIT_GREASE_PENCIL`) goes through the generic `EDIT`.
- `brush_modes`: modes that carry brushes → `mode` value exposed by `/brushes`.
  Both are the same identifier: use this table to know whether a mode has brushes.

### GET /capabilities

**Discovery**: API version + endpoints + invocable ops, so that the client can
**feature-detect** instead of probing blindly. Static (no `bpy`), so the reply is
immediate.

```bash
curl http://localhost:17112/capabilities
```

```json
{
  "status": "ok", "code": 200, "op": "query.capabilities", "api_version": "0.1",
  "result": {
    "api_version": "0.1",
    "protocol_version": "0.1",
    "server": "blueberry",
    "endpoints": [
      { "method": "GET",  "path": "/paths",    "kind": "live", "op": "query.paths" },
      { "method": "POST", "path": "/command",  "kind": "live" }
    ],
    "ops": ["brush.activate", "menu.call", "mode.set", "operator.run", "property.get", "..."]
  }
}
```

- `api_version` / `protocol_version`: versions of the HTTP / WebSocket surfaces.
- `endpoints`: served routes. `kind` = `static`
  (fixed data) or `live` (re-read through the command queue). `op` = value of the `op` field of the route's
  response (not necessarily an invocable op).
- `ops`: names of the ops invocable through [`POST /command`](#post-command) (≡ the dispatch
  allowlist), sorted. `params` details: [COMMANDS.md](COMMANDS.md).

### GET /menus

Registered Blender menus, usable with `menu.call`. **Live** (introspects
`bpy.types`), so the reply is **enveloped**. Optional `?prefix=` parameter to filter
the `bl_idname`s. Each entry uses the native `bl_idname` / `bl_label` keys.

```bash
curl "http://localhost:17112/menus?prefix=VIEW3D_MT"
```

```json
{
  "status": "ok",
  "code": 200,
  "op": "query.menus",
  "result": {
    "count": 1,
    "menus": [{ "bl_idname": "VIEW3D_MT_object", "bl_label": "Object", "doc": "..." }]
  }
}
```

### GET /ops

**Live** catalog of `bpy.ops` (**enveloped** reply). Without a parameter: list of
families (`result.categories`) and links to their documentation (`result.docs`). With `?category=<family>`: all operators of the
family (`result.ops`) with their typed params and their `poll` for the current mode
(≡ the `query.ops` op).

```bash
curl http://localhost:17112/ops                  # families
curl "http://localhost:17112/ops?category=object" # ops of bpy.ops.object.*
curl "http://localhost:17112/ops?index=1"          # families + index of all ops
```

Each operator: `{ "idname", "name", "label", "description", "doc", "poll", "params" }`.
It is the introspection tool to discover what to send to `operator.run`.

Without `category`, `index=1` adds `result.index`: all operators `[{ "idname", "label" }]`
(~2,500, ~170 KB, without params or poll) for client-side search.

Each param describes what is needed to draw the right field (absent keys do not apply):

| Key | Description |
|-----|-------------|
| `type` | `boolean`, `int`, `float`, `string`, `enum`, `pointer`, `collection` |
| `required` | Mandatory param |
| `label`, `description` | Blender name and help text (in English) |
| `default` | Default value; list for an array, sorted list for a multi-value enum |
| `min`, `max` | Hard bounds (`int`, `float`) |
| `soft_min`, `soft_max`, `step`, `precision` | Blender slider bounds, step and decimals |
| `subtype`, `unit` | E.g. `DISTANCE` / `LENGTH`, `ANGLE` / `ROTATION`, `FACTOR`, `PERCENTAGE` |
| `array_length` | Array of N values (vector, color…) |
| `enum`, `enum_items` | Identifiers; and `{id, label, description}` for each |
| `enum_flag` | Multi-value enum (set) |

```json
"offset": {"type": "float", "required": false, "label": "Width", "description": "Bevel amount",
           "subtype": "DISTANCE", "unit": "LENGTH", "min": 0.0, "max": 1000000.0,
           "soft_min": 0.0, "soft_max": 100.0, "step": 1.0, "precision": 3, "default": 0.0}
```

### GET /radial-controls

**Live** catalog of brush radial controls (**enveloped** reply, ≡ the
`query.radial_controls` op). Returns `wm.radial_control` blocks **ready to send back as
is** to `operator.run`, grouped by mode — so the client has **no hard-coded RNA
path**. Optional `?mode=` parameter (`mode_set` vocabulary) for a single mode; without it, the 8
brush modes (`SCULPT`, `TEXTURE_PAINT`, `VERTEX_PAINT`, `WEIGHT_PAINT` and the 4
Grease Pencil modes `PAINT_GREASE_PENCIL`, `SCULPT_GREASE_PENCIL`, `VERTEX_GREASE_PENCIL`,
`WEIGHT_GREASE_PENCIL`).

```bash
curl http://localhost:17112/radial-controls                                # all modes
curl "http://localhost:17112/radial-controls?mode=SCULPT"                  # one mode
curl "http://localhost:17112/radial-controls?mode=PAINT_GREASE_PENCIL"     # GP draw
```

```json
{
  "status": "ok", "code": 200, "op": "query.radial_controls",
  "result": {
    "SCULPT": {
      "size": {
        "idname": "wm.radial_control",
        "mode": "SCULPT",
        "args": {
          "data_path_primary": "tool_settings.sculpt.brush.size",
          "data_path_secondary": "tool_settings.sculpt.unified_paint_settings.size",
          "use_secondary": "tool_settings.sculpt.brush.use_unified_size",
          "...": "..."
        },
        "available": true,
        "value": 50.0
      }
    }
  }
}
```

The bridge generates these blocks exactly like Blender's default keymap (it knows the
installed version): the native `use_secondary` mechanism points to the **mode's**
`unified_paint_settings` (per mode in Blender 5.x), and the operator itself picks between
`brush.<prop>` and the unified setting. `available` / `value` (live, ignored by `operator.run`)
tell whether the path resolves now and its current value. Details: [COMMANDS.md](COMMANDS.md#queryradial_controls).

The example above is for Blender ≥ 5.3, where the `use_unified_*` toggle lives on the
**brush**. Up to 5.2, `use_secondary` is
`tool_settings.sculpt.unified_paint_settings.use_unified_size`: the bridge detects the
layout live, the client has nothing to do, except request again the blocks it has
cached.

Each mode reproduces its keymap block **exactly**: up to 5.2, Grease Pencil draw
mode only has a `data_path_primary` (Blender does not use the unified settings
there; since 5.3 it has the full block), and the weight modes (mesh and GP) have an extra
`weight` control.

### GET /keymap

Shortcuts **actually active** in the current context (enveloped reply, ≡ the
`query.keymap` op). Read from `keyconfigs.active`, so **user customizations
included**: the client has no hard-coded shortcut table.

| Query param | Default | Description |
|-------------|---------|-------------|
| `mode` | current mode | `bpy.context.mode` value (e.g. `PAINT_GREASE_PENCIL`). |
| `editor` | — | `Area.ui_type` view (see [GET /editors](#get-editors)): **only** the shortcuts specific to that view (e.g. `ShaderNodeTree` → `Node Editor`, `Node Generic` keymaps). For `VIEW_3D`, those of the `mode` + the view. The returned commands run in an area of that view. |
| `include_generic` | `true` (`false` with `editor`) | Adds the keymaps valid everywhere (`3D View`, `Object Non-modal`, `Frames`, `Screen`, `Window`; with `editor`: `Screen`, `Window`). |

```bash
curl http://localhost:17112/keymap                                  # current mode
curl "http://localhost:17112/keymap?mode=SCULPT&include_generic=false"
curl "http://localhost:17112/keymap?editor=ShaderNodeTree"          # Shader Editor shortcuts
curl "http://localhost:17112/keymap?editor=VIEW_3D&mode=SCULPT"     # 3D View in Sculpt
```

With `editor`, each `command` carries `params.editor`: `operator.run` then runs
the operator **in an area of that view** (the one under the mouse if it matches),
and replies `409` if none is open in Blender.

```json
{
  "status": "ok", "code": 200, "op": "query.keymap",
  "result": {
    "mode": "PAINT_GREASE_PENCIL",
    "editor": null,
    "count": 6,
    "keymaps": [
      {
        "name": "Grease Pencil Draw Mode",
        "space_type": "EMPTY", "region_type": "WINDOW",
        "keymap_items": [
          {
            "idname": "wm.radial_control",
            "type": "F", "value": "PRESS",
            "ctrl": false, "shift": false, "alt": false, "oskey": false, "any": false,
            "key_modifier": "NONE", "map_type": "KEYBOARD",
            "active": true, "is_user_modified": false, "repeat": false, "id": 42,
            "shortcut": "F",
            "properties": { "data_path_primary": "tool_settings.gpencil_paint.brush.size" },
            "command": {
              "op": "operator.run",
              "params": {
                "idname": "wm.radial_control",
                "args": { "data_path_primary": "tool_settings.gpencil_paint.brush.size" },
                "mode": "PAINT_GREASE_PENCIL"
              }
            }
          }
        ]
      }
    ]
  }
}
```

Item fields are those of `bpy.types.KeyMapItem`, except the modifiers: `ctrl`, `shift`, `alt` and
`oskey` are booleans (`true`: the shortcut needs the key held), and `any` is `true` for an item that
fires whatever the modifiers are. Added to them are `shortcut`
(readable label), `properties` (**only** what the keymap sets on the operator,
via `is_property_set` — so the actual call kwargs) and `command`, a block **that can be sent back
as is** to `POST /command`. To replay by key rather than by operator:
[`keymap.run`](COMMANDS.md#keymaprun).

### GET /editors

Catalog of the Blender **views** the bridge can recognize and target (enveloped
reply, served without going through Blender). Identifier = `bpy.types.Area.ui_type`,
finer than `Area.type` (distinguishes Shader / Compositor / Geometry Nodes, Timeline /
Dope Sheet, Graph / Drivers, Image / UV…). 23 views, checked on Blender 5.3.

```json
{
  "status": "ok", "code": 200, "op": "query.editors",
  "result": {
    "editors": [
      { "ui_type": "VIEW_3D", "label": "3D View", "space_type": "VIEW_3D" },
      { "ui_type": "ShaderNodeTree", "label": "Shader Editor", "space_type": "NODE_EDITOR" },
      { "ui_type": "TIMELINE", "label": "Timeline", "space_type": "DOPESHEET_EDITOR" }
    ]
  }
}
```

To know the view **under the mouse** (where Blender sends shortcuts), watch
`area.ui_type`. It needs the add-on's capture modal, on by default.

### POST /command

Single control channel. JSON body `{ "op": "...", "params": { ... } }`. All
`op`s, their `params` and return codes are documented in
**[COMMANDS.md](COMMANDS.md)**.

```bash
curl -X POST http://localhost:17112/command \
  -H "Content-Type: application/json" \
  -d '{"op": "mode.set", "params": {"mode": "SCULPT"}}'
```

`Content-Type: application/json` is required (otherwise `415`). The codes are those of the
[response envelope](#response-envelope).

### Access guard (web pages)

Any request (HTTP **and** WebSocket) carrying an `Origin` header outside the allowlist
receives `403`, without a CORS header: a web page can neither control Blender nor read the
context. A `Host` that does not designate the local machine is also refused (*DNS
rebinding*), unless the server listens on all interfaces (`0.0.0.0`). A request without `Origin`
that the browser marks as coming from another page (`Sec-Fetch-Site: cross-site` or `same-site`:
image, link…) is refused too. Clients without these headers (Stream Deck plugin, curl, scripts) are
not affected. Allowlist: the add-on's "Allowed web origins" preference, read when the server
starts. It is empty by default: no web page is allowed until you add its origin (for the test web
client: `http://localhost:5173`).

### OPTIONS (CORS)

The preflight of an allowlisted origin receives `204` with
`Access-Control-Allow-Origin: <that origin>` (never `*`), `Vary: Origin`,
`GET, POST, OPTIONS` and the `Content-Type` header.
