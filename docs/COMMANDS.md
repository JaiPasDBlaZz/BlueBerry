# Command reference (`POST /command`)

Control goes through a single endpoint: `POST /command` with a JSON body
`{ "op": "...", "params": { ... } }`. Each `op` is routed to a handler
(`bridge/handlers/<family>.py`) executed **on the Blender main thread**. The same ops
can also be sent over WebSocket (`{"type":"command","id","op","params"}`, see
[API.md](API.md#websocket-protocol)).

- Op names and the fields of the envelope are the bridge's own. The values they carry (modes,
  operators, data paths, menus, editors, keys) are Blender's, unchanged: see
  [API.md § Names](API.md#names-bpy-or-bridge).
- Transport / HTTP codes / other endpoints: see [API.md](API.md).
- How to **add** an op: see [CONTRIBUTING.md](CONTRIBUTING.md#adding-a-command).

> ⚠️ **Full control, no allowlist.** `operator.run` runs any `bpy.ops.*`
> and `property.set` writes any path under `bpy.context` or `bpy.data` — including destructive
> operations. `property.get` reads any path without changing anything.
> Trusted local use only. See [README § Security](../README.md#security).

---

## General shape

**Request:**

```json
{ "op": "mode.set", "params": { "mode": "SCULPT" } }
```

**Response — success:**

```json
{ "status": "ok", "code": 200, "op": "mode.set", "result": { "mode": "SCULPT" } }
```

**Response — error:**

```json
{ "status": "error", "code": 409, "op": "mode.set", "error": "no active object to change mode" }
```

| Field | Description |
|-------|-------------|
| `status` | `"ok"` or `"error"`. |
| `code` | Application code, mapped to the HTTP status (200/400/404/409/500/503). |
| `op` | The executed op (echoed back). |
| `result` | (ok) Op-specific payload. |
| `error` | (error) Human-readable message. `script.run` adds details in `result`. |

**Codes:** `200` ok · `400` unknown op, missing or invalid params, value refused by Blender ·
`404` asset, library or brush preview not found ·
`409` not possible in the current state (wrong mode, unavailable path, editor not open, menu
without a window) ·
`500` the operator or the script failed, unexpected exception ·
`503` server/Blender thread unavailable, or not started within 5 s (a command that
has started is never cut off: the reply comes when it ends).

### Automatic mode switch (`mode` / `auto_mode`)

Several ops (`operator.run`, `keymap.run`, `property.set`, `property.adjust`) accept a `mode`
param (`mode_set` vocabulary, see [`GET /modes`](API.md#get-modes)). If given, the
bridge ensures that mode **before** acting (`object.add` always asks for Object Mode this way):

- if Blender is already in a compatible `bpy.context.mode` → nothing to do;
- otherwise, if `auto_mode` is on (default, configurable in the preferences or via the
  `auto_mode: true|false` param) → switches through `object.mode_set`;
- otherwise → `409` (send `mode.set` first).

---

## Ops index

| Op | Role | Handler |
|----|------|---------|
| [`mode.set`](#modeset) | Changes the Blender mode | `mode.py` |
| [`operator.run`](#operatorrun) | Runs any `bpy.ops.*` | `operator.py` |
| [`property.set`](#propertyset) | Writes a property (any data path) | `property.py` |
| [`property.adjust`](#propertyadjust) | Adjusts a numeric property (delta/factor) | `property.py` |
| [`property.get`](#propertyget) | Reads a property (any data path) | `property.py` |
| [`brush.activate`](#brushactivate) | Activates a brush (asset) | `brush.py` |
| [`object.set_active`](#objectset_active) | Makes an object active + selected | `object.py` |
| [`material.apply`](#materialapply) | Applies a material to the active object | `asset.py` |
| [`object.add`](#objectadd) | Adds an object to the scene | `asset.py` |
| [`node_group.add`](#node_groupadd) | Adds a node group as a modifier or a node | `asset.py` |
| [`menu.call`](#menucall) | Opens a Blender menu | `menu.py` |
| [`keymap.run`](#keymaprun) | Plays a shortcut of the current context | `keymap.py` |
| [`script.run`](#scriptrun) | Runs a Python file (`.py`) | `script.py` |
| [`query.paths`](#querypaths) | Reads a list of data paths (≡ `GET /paths`) | `query_state.py` |
| [`query.objects`](#queryobjects) | View layer objects (≡ `GET /objects`) | `query_state.py` |
| [`query.brushes`](#querybrushes) | Available brushes (≡ `GET /brushes`) | `query_state.py` |
| [`query.brush_preview`](#querybrush_preview) | Preview of one brush (the image of `GET /brushes/preview`) | `query_state.py` |
| [`query.brush_previews`](#querybrush_previews) | Brush previews (≡ `GET /brush-previews`) | `query_state.py` |
| [`query.editors`](#queryeditors) | Editors (≡ `GET /editors`) | `query_keymap.py` |
| [`query.ops`](#queryops) | `bpy.ops` catalog (≡ `GET /ops`) | `query_ops.py` |
| [`query.menus`](#querymenus) | Registered menus (≡ `GET /menus`) | `query_menus.py` |
| [`query.keymap`](#querykeymap) | Active shortcuts of the mode (≡ `GET /keymap`) | `query_keymap.py` |
| [`query.radial_controls`](#queryradial_controls) | `wm.radial_control` blocks per mode (≡ `GET /radial-controls`) | `query_radial.py` |

`GET /modes` and `GET /capabilities` have no op: they are only served over HTTP. The list of ops of
a running bridge is in [`GET /capabilities`](API.md#get-capabilities).

---

## mode.set

Changes the Blender mode through `object.mode_set`.

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `mode` | string | ✅ | `mode_set` vocabulary (= enum of `bpy.ops.object.mode_set`): `OBJECT`, `EDIT`, `SCULPT`, `VERTEX_PAINT`, `WEIGHT_PAINT`, `TEXTURE_PAINT`, `POSE`, `PARTICLE_EDIT`, `SCULPT_CURVES`, `PAINT_GREASE_PENCIL`, `SCULPT_GREASE_PENCIL`, `VERTEX_GREASE_PENCIL`, `WEIGHT_GREASE_PENCIL`. |
| `toggle` | bool | | Toggles (off if already in that mode). Default `false`. |

> **Grease Pencil**: GP draw, sculpt, weight and vertex modes have their own
> `mode_set` value (identical to their `bpy.context.mode`). GP **edit** mode, however, goes
> through the generic `EDIT` — like meshes: `{"mode": "EDIT"}` on a
> `GREASEPENCIL` object gives `bpy.context.mode == "EDIT_GREASE_PENCIL"`.

`result`: `{ "mode": "<resulting bpy.context.mode>" }`. Errors: `400` for an
unknown mode, `409` if there is no active object or if it does not have this mode (`POSE` on a
mesh…).

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"mode.set","params":{"mode":"SCULPT"}}'
```

---

## operator.run

Runs **any** `bpy.ops.<family>.<op>` operator. To discover operators
and their params: [`GET /ops?category=<family>`](API.md#get-ops) or [`query.ops`](#queryops).

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `idname` | string | ✅ | `"<family>.<op>"`, e.g. `"object.shade_smooth"`, `"transform.translate"`. |
| `args` | object | | kwargs passed as is to the operator. Default `{}`. |
| `execute` | bool | | `false` (default) = `INVOKE_DEFAULT` (like a click: modal/popup possible); `true` = `EXEC_DEFAULT` (applies `args` immediately, headless). |
| `mode` | string | | Switches to this mode first (see [auto-mode](#automatic-mode-switch-mode--auto_mode)). |
| `auto_mode` | bool | | Overrides the auto-switch preference for this call. |
| `editor` | string | | View to run in, `Area.ui_type` (see [GET /editors](API.md#get-editors)), e.g. `"ShaderNodeTree"` for a `node.*`. Default `VIEW_3D`. The area under the mouse takes priority; `409` if no area of that view is open. |

`result`: `{ "idname", "result": "FINISHED"|"RUNNING_MODAL", "mode" }`.

`RUNNING_MODAL`: the operator is waiting for the user, for example to move the mouse. Errors: `400`
if the operator does not exist or refuses its arguments (unknown name, wrong type, value outside an
enum), `409` for the mode, the editor or the window (below), `500` if the
operator is refused here (its `poll` fails), fails or is cancelled.

**Without a window** (`blender -b`), an operator that only opens a menu, a pie, a panel or a search
(`wm.call_menu`, `wm.call_menu_pie`, `wm.call_panel`, `wm.search_menu`…) gets a `409`: several of them
would crash Blender. The others run, without their dialog: `execute: false` then acts like `true`.

> **Blender bugs**: without a window, Blender 5.3.1 also crashes, with or without the bridge, on
> `transform.*` and many sculpt operators in Sculpt Mode (pass `"mode": "OBJECT"` to `transform.*`),
> and on `view3d.select`, `view3d.select_box`, `view2d.pan` and `view2d.scroll_*`. The bridge does not
> stop these.

```bash
# Smooth the active object (immediate)
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"operator.run","params":{"idname":"object.shade_smooth","mode":"OBJECT","execute":true}}'

# Translation with arguments, in Object Mode
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"operator.run","params":{"idname":"transform.translate","mode":"OBJECT","execute":true,"args":{"value":[0,0,1]}}}'
```

---

## script.run

Runs a Python file like **Run Script** in the Text Editor: `__name__` is `"__main__"`. Without
`mode` or `editor`, `bpy.context` is that of the editor under the mouse, failing that a 3D View.
The whole script is a single undo step.

**Off by default.** The user allows it in Blender: **Preferences ▸ Add-ons ▸** the add-on **▸ Allow
clients to run scripts**. Until then the answer is `403`, and so is `operator.run` with
`script.python_file_run` or `script.execute_preset`. The change applies at once.

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `path` | string | ✅ | Absolute path of a `.py` file **on the computer running Blender**. The file is read again on every run. |
| `mode` | string | | `mode_set` vocabulary (see [`mode.set`](#modeset)): switches to this mode first, then runs in a 3D View. Blender stays in that mode. |
| `editor` | string | | `Area.ui_type` of [`query.editors`](#queryeditors): runs in an open editor of this kind (the one under the mouse first). Not with `mode`. |

`result`: `{ "path", "output" }`, where `output` is what the script printed (20,000
characters at most; it also goes to the Blender console).

Errors: `403` while scripts are not allowed, `400` if the path is not an existing `.py` file, if `mode` or `editor` is unknown or if the
script does not compile, `409` if the mode cannot be reached (no active object, mode the object
does not have) or if no editor of that kind is open: the script does not run. `500` if
it raises or exits with an error (`sys.exit(1)`). Except for a wrong path, the error comes with
`result`: `{ "line", "traceback", "output" }` (`line`: in this file, or `null`).

Blender is frozen while the script runs, like in the Text Editor.

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"script.run","params":{"path":"/home/me/scripts/cleanup.py"}}'
```

---

## property.set

Assigns **any** property, from `bpy.context` or `bpy.data`. Blender validates the type (error
converted to `400`) and may clamp the value.

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `path` | string | ✅ | [Data path](API.md#data-paths) written as in Python: `"scene.frame_current"`, `"active_object.location[2]"`, `"active_object.modifiers[\"Subdivision\"].levels"`, `"bpy.data.objects[\"Cube\"].hide_viewport"`. |
| `value` | any | ✅ | Value to write (scalar, or list for a vector or a multi-value enum). |
| `mode` | string | | Switches mode first. |
| `auto_mode` | bool | | Overrides the auto-switch. |

`result`: `{ "path", "value": <effective value read back> }`. Errors: `409` if the path
is unavailable (e.g. no active object), `400` if Blender refuses the value.

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"property.set","params":{"path":"scene.frame_current","value":42}}'
```

---

## property.adjust

Adjusts a **numeric** property by delta and/or factor: `new = current * factor + delta`.
Remote equivalent of `F` (brush size) / `Shift+F` (strength).

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `path` | string | ✅ | [Data path](API.md#data-paths) of a number. |
| `delta` | number | ◑ | Added after the factor. |
| `factor` | number | ◑ | Multiplier. |
| `mode` / `auto_mode` | | | As above. |

◑: at least one of `delta` / `factor` is required. `result`:
`{ "path", "previous", "value" }`. An integer property is rounded. Error `400` if the property is
not numeric, `409` if the path is unavailable.

```bash
# +10 to the sculpt brush size
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"property.adjust","params":{"path":"tool_settings.sculpt.brush.size","delta":10}}'
```

---

## property.get

Reads **any** property, from `bpy.context` or `bpy.data`, **without changing it**. Useful to
display a live value (brush size, strength…) or to **check** that a data path resolves — for
example the paths of a `radial_control` catalog — without triggering a modal operator.

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `path` | string | ✅ | [Data path](API.md#data-paths) (e.g. `tool_settings.sculpt.unified_paint_settings.size`, `bpy.data.scenes[0].name`). |

No `mode` / `auto_mode` param: reading never switches mode.

`result`: `{ "path", "value", "exists" }`. **A path that is missing or unavailable in the
current context is not an error**: the response stays `200` with
`{ "value": null, "exists": false }` (not a `409`). The client can thus tell
"valid path" from "invalid path" without parsing a message.

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"property.get","params":{"path":"tool_settings.sculpt.unified_paint_settings.size"}}'
# -> { "status":"ok", "code":200, "op":"property.get",
#      "result":{ "path":"...", "value":50.0, "exists":true } }
```

---

## brush.activate

Activates a brush through `bpy.ops.brush.asset_activate`. The values come from
[`GET /brushes`](API.md#get-brushes). **The current mode must already match** the
brush's mode (no auto-switch here — send `mode.set` first): otherwise `409`. Without a window
(`blender -b`), a Grease Pencil brush also gets a `409`: Blender 5.0 crashes when it activates one.

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `asset_library_type` | string | ✅ | `"LOCAL"`, `"ESSENTIALS"` or `"CUSTOM"` (field of `/brushes`). |
| `relative_asset_identifier` | string | ✅ | Relative identifier of the asset (field of `/brushes`). |
| `mode` | string | ✅ | Owning mode of the brush, **Blender object mode identifier** (= `mode.set` vocabulary): `SCULPT`, `VERTEX_PAINT`, `WEIGHT_PAINT`, `TEXTURE_PAINT`, `SCULPT_CURVES`, `PAINT_GREASE_PENCIL`, `SCULPT_GREASE_PENCIL`, `VERTEX_GREASE_PENCIL`, `WEIGHT_GREASE_PENCIL`. Use the `mode` field of `/brushes` as is. |
| `asset_library_identifier` | string | | Default `""`. Library name for a `CUSTOM` brush (field of `/brushes`). |
| `use_toggle` | bool | | Default `false`. |

`result`: `{ "active_brush": "<active brush name>" }`.

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"brush.activate","params":{"mode":"SCULPT","asset_library_type":"ESSENTIALS","relative_asset_identifier":"brushes/essentials_brushes-mesh_sculpt.blend/Brush/Clay Strips"}}'
```

---

## object.set_active

Targets an object by name (in the current view layer): selects it and makes it active. The other
selected objects stay selected. If another object is in Edit, Sculpt or a paint mode, it goes back to
Object mode first, as when you click an object in Blender.

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | ✅ | Object name. |

`result`: `{ "active_object": "<name>" }`. Error `400` if the object is not found.

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"object.set_active","params":{"name":"Cube"}}'
```

---

## material.apply

Puts a material in the active material slot of the active object, in any mode. The slot is created
if the object has none.

The material comes from an asset library or from the open file. `material.apply`,
[`object.add`](#objectadd) and [`node_group.add`](#node_groupadd) take the same reference, the one of
`brush.activate`:

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `asset_library_type` | string | ✅ | `"LOCAL"` (the open file), `"ESSENTIALS"` or `"CUSTOM"`. |
| `relative_asset_identifier` | string | ✅ | `"<file>.blend/Material/<name>"`, with the file relative to the library folder; `"Material/<name>"` for `LOCAL`. The middle part is `Object` or `NodeTree` for the other two commands. |
| `asset_library_identifier` | string | | Default `""`. Library name for `CUSTOM`. |

A data-block of a library is appended to the open file, like Blender's "Append (Reuse Data)": the
next calls use the same material or node group again. With `LOCAL`, the data-block does not have to
be marked as an asset.

`result`: `{ "material": "<name>", "object": "<name>" }`. Error `404` if the library, the file or the
name is not found, `409` if there is no active object or if it cannot have a material.

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"material.apply","params":{"asset_library_type":"LOCAL","relative_asset_identifier":"Material/Material"}}'
```

---

## object.add

Adds an object to the scene at the 3D cursor, selected and active. Same parameters as
[`material.apply`](#materialapply), plus `auto_mode` (see
[Automatic mode switch](#automatic-mode-switch-mode--auto_mode)): the command needs Object Mode.

Each call adds a new object. One from a library shares its mesh with the previous ones; one from the
open file is duplicated following Blender's *Duplicate Data* preferences. An object that needs others
(parent, armature…) brings them along, and they all keep the place they have in their file.

`result`: `{ "object": "<name>" }`. Error `404` if the object is not found.

---

## node_group.add

Uses a node group where it belongs. Same parameters as [`material.apply`](#materialapply).

| Node group | Result |
|------------|--------|
| Geometry Nodes, usable as a modifier | Modifier on the active object. If the mouse is over a Geometry Nodes editor: node in that editor. |
| Other Geometry Nodes group, shader, compositor, texture | Node in the editor of that type, the one under the mouse first: at the mouse, otherwise in the middle of the view. |

`result`: `{ "node_group", "object", "modifier" }` or `{ "node_group", "node_tree", "node" }`. Error
`404` if the group is not found, `409` if there is nowhere to add it (no active object, object
without modifiers, no such editor or no tree open in it).

---

## menu.call

Opens a registered Blender menu through `wm.call_menu`. To list menus:
[`GET /menus`](API.md#get-menus) or [`query.menus`](#querymenus).

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | ✅ | Menu `bl_idname`, e.g. `"VIEW3D_MT_object"`. |

`result`: `{ "menu": "<bl_idname>" }`. Error `409` if Blender has no window (`blender -b`).

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"menu.call","params":{"name":"VIEW3D_MT_object"}}'
```

---

## keymap.run

Plays **the shortcut of the current context**, by its key combination: the bridge
resolves it in the mode's keymaps (see [`query.keymap`](#querykeymap)) and runs the bound
operator **with the properties the keymap attaches to it**. The client sends `F`, not a
data path: in Grease Pencil this triggers `wm.radial_control` on
`tool_settings.gpencil_paint.brush.size`; in sculpt, on `tool_settings.sculpt.brush.size`.

The params mirror the fields of `bpy.types.KeyMapItem`.

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `type` | string | ✅ | Blender event type: `"F"`, `"TAB"`, `"NUMPAD_ASTERIX"`… |
| `value` | string | | `"PRESS"` (default), `"RELEASE"`, `"CLICK_DRAG"`… |
| `ctrl` / `shift` / `alt` / `oskey` | bool | | Modifiers. Default `false`. |
| `key_modifier` | string | | Held modifier key (e.g. `"D"`). Default `"NONE"`. |
| `include_generic` | bool | | Also searches the global keymaps (`3D View`, `Window`…). Default `true`. |
| `execute` | bool | | `false` (default) = `INVOKE_DEFAULT` (like a real key press: modal/popup possible); `true` = `EXEC_DEFAULT`. |
| `mode` | string | | Switches to this mode **before** resolving (keymaps depend on the mode). |
| `auto_mode` | bool | | Overrides the auto-switch preference. |

`result`: `{ "shortcut", "keymap", "idname", "args", "result", "mode" }` — `keymap` is
the Blender name of the winning keymap (e.g. `"Grease Pencil Draw Mode"`), `args` the
properties actually passed. Error `409` if no shortcut matches in the
current context (the message lists the keymaps searched), or if it opens a menu and Blender has
[no window](#operatorrun).

```bash
# Opens the "Active Material" menu of GP draw mode (U), whatever its actual binding
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"keymap.run","params":{"type":"U"}}'

# Radial brush strength (Shift+F) — data path chosen by the mode's keymap
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"keymap.run","params":{"type":"F","shift":true}}'
```

> **Limitation**: resolution reproduces the **per-mode** priority (mode keymap
> first, then the generic ones), not the whole Blender event dispatch
> (active tool, region under the mouse, running modal operator). Mouse shortcuts
> are listed by `query.keymap` but make no sense when played without a cursor.

---

## Read ops (query.*)

These ops are the "command" version of the GET endpoints, usable over WebSocket. They read `bpy`
live on the main thread and change nothing.

### query.paths

Reads several [data paths](API.md#data-paths) in a single pass on the main
thread. An unresolvable path is `null`.

| Param | Type | Description |
|-------|------|-------------|
| `paths` | string[] | ≤ 256 paths. |

`result`: `{ "values": { "<path>": <value>, ... } }`.

### query.objects

View layer objects: `{ "count", "objects": [{ "name", "type", "active" }] }`,
sorted by name, 500 at most. No param.

### query.brushes

Brushes of the open file, of Blender (essentials) and of your asset libraries:
`{ "count", "brushes": [...] }`, see [GET /brushes](API.md#get-brushes). No param.

### query.brush_preview

Preview of one brush, as a 144 px square PNG: `{ "size": 144, "preview": "data:image/png;base64,…" }`.
[`GET /brushes/preview`](API.md#get-brushespreview) serves the same image directly. `404` if the brush
does not exist or has no preview.

| Param | Type | Description |
|-------|------|-------------|
| `asset_library_type` | string | **Required.** `"ESSENTIALS"`, `"CUSTOM"` or `"LOCAL"`. |
| `relative_asset_identifier` | string | **Required.** As given by `query.brushes`. |
| `asset_library_identifier` | string | Library name, for `"CUSTOM"`. Absent → every user library is searched. |

### query.brush_previews

Previews of the activatable brushes, as 96 px square PNGs: `{ "size": 96, "previews":
{ "<asset_library_type>|<asset_library_identifier>|<relative_asset_identifier>": "data:image/png;base64,…" } }`.
The key reuses the activation reference of `query.brushes`. A brush without a preview is
absent. Read in a throwaway `bpy.data.temp_data()` (the open file is not touched),
cached per .blend file as long as it does not change.

| Param | Type | Description |
|-------|------|-------------|
| `mode` | string | Brush mode (e.g. `"SCULPT"`). Absent → all. |

### query.ops

`bpy.ops` catalog. Equivalent of [`GET /ops`](API.md#get-ops).

| Param | Type | Description |
|-------|------|-------------|
| `category` | string | `bpy.ops` family (e.g. `"object"`). Absent → list of families. |
| `index` | bool | Without `category`: adds `index`, the `idname` and label of every operator. |

### query.editors

Editors the bridge can recognize and target. No param. Equivalent of
[`GET /editors`](API.md#get-editors).

### query.menus

Registered menus. Equivalent of [`GET /menus`](API.md#get-menus).

| Param | Type | Description |
|-------|------|-------------|
| `prefix` | string | Filters the `bl_idname`s by prefix (e.g. `"VIEW3D_MT"`). |

### query.keymap

Active shortcuts of the context, read from `keyconfigs.active` (so user customizations
included). Equivalent of [`GET /keymap`](API.md#get-keymap).

| Param | Type | Description |
|-------|------|-------------|
| `mode` | string | `bpy.context.mode` value (e.g. `PAINT_GREASE_PENCIL`). Absent → current mode. |
| `editor` | string | `Area.ui_type`: only the shortcuts of that editor, and commands that run in it. |
| `include_generic` | bool | Adds the keymaps valid everywhere, as in [`GET /keymap`](API.md#get-keymap). Default `true`, `false` with `editor`. |
| `keymaps` | list[str] | Explicit keymap names (e.g. `["Grease Pencil Draw Mode"]`), used instead of the ones of the mode or the editor. |

`result` = `{ "mode", "editor", "count", "keymaps": [{ name, space_type, region_type, keymap_items }] }`.
Each item carries the fields of `bpy.types.KeyMapItem` + `shortcut` (label), `properties`
(what the keymap actually sets) and `command`, a block ready for `POST /command`.

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"query.keymap","params":{"keymaps":["Grease Pencil Draw Mode"]}}'
# result.keymaps[0].keymap_items[i].command -> {"op":"operator.run","params":{…}}
```

### query.radial_controls

Catalog of **radial controls** (brush size / strength / angle) ready to send back
**as is** to [`operator.run`](#operatorrun), grouped by mode. Equivalent of
[`GET /radial-controls`](API.md#get-radial-controls).

Goal: the client has **no hard-coded RNA path**. The bridge, which knows the
Blender version, generates the `wm.radial_control` blocks exactly like the default keymap —
including the native `use_secondary` / `data_path_secondary` mechanism that points to the
**mode's** `unified_paint_settings` (in Blender 5.x it is per mode, no longer global).
The operator itself picks between `brush.<prop>` and the unified setting according to the
`use_unified_*` toggle: the client does not even need to know whether it is on.

> **Blender ≥ 5.3**: the `use_unified_*` toggles moved to the **brush**
> (`brush.use_unified_size`, on by default for size); the one on
> `unified_paint_settings` is deprecated and no longer read. The bridge detects this live
> (RNA) and points `use_secondary` / `fill_color_override_test_path` at the brush.
> GP draw also switches to the full (unified) template. A client that cached
> old blocks must request them again.

| Param | Type | Description |
|-------|------|-------------|
| `mode` | string | `mode_set` vocabulary, restricts to one mode. Absent → the 8 brush modes (`SCULPT`, `TEXTURE_PAINT`, `VERTEX_PAINT`, `WEIGHT_PAINT` + the 4 Grease Pencil modes). A mode without radial controls → `400`. |

`result` = `{ "<MODE>": { "<control>": { "idname", "args", "mode", "available", "value"? } } }`.
Controls: `size`, `strength`, and depending on the mode `weight` / `angle` / `mask_angle` — each
mode reproduces its keymap block exactly (up to 5.2, GP draw only has a
`data_path_primary`, without unified settings; the weight modes have an extra `weight`). Each block is
directly usable: `{"op":"operator.run","params": <block>}` (the block carries
`mode`, so operator.run switches to the right mode first). `available` tells whether
`data_path_primary` resolves **now** (e.g. `false` if no brush is active in that
mode); `value` (live) is only present if resolvable — operator.run ignores these two
meta fields.

```bash
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"query.radial_controls","params":{"mode":"SCULPT"}}'
# result.SCULPT.size.args.data_path_primary  = "tool_settings.sculpt.brush.size"
# result.SCULPT.size.args.use_secondary      = "tool_settings.sculpt.brush.use_unified_size"   (≥ 5.3)
#                                            = "tool_settings.sculpt.unified_paint_settings.use_unified_size"   (≤ 5.2)

# ... then trigger the radial brush size, block sent back as is:
curl -X POST localhost:17112/command -H "Content-Type: application/json" \
  -d '{"op":"operator.run","params":{"idname":"wm.radial_control","mode":"SCULPT","args":{ ... }}}'
```
