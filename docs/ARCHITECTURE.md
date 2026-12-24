# Architecture

This document describes the internal organization of the add-on: the layers, the
dependency rules that isolate them, the threading model, the invariants, and the two
data flows (outbound = observed state, inbound = commands).

---

## Layered overview

The add-on is split into layers with **one-way dependencies**. A lower layer never
knows about a higher layer, and some layers never import each other
(see [Dependency rules](#dependency-rules-structural-invariants)).

```
                       __init__.py  (assembler / injection)
                            │  assembles and starts everything
       ┌────────────┬───────┼───────────────┬───────────────┐
       ▼            ▼       ▼                ▼               ▼
   preferences  operators  bridge/       transport/        ui/
   network_panel           (orchestrates) (network)    (viewport overlay)
                              │              │           standalone:
                              ▼              │           imports NEITHER
                          context/           │           transport/ NOR bridge/
                       (reads bpy.context)   │
                              │              │
                              ▼              ▼
                            core/  (config, types, logging — pure)
```

### Role of each layer

| Layer | Package | Responsibility | Imports `bpy`? |
|-------|---------|----------------|----------------|
| **Core** | `core/` | `BridgeConfig` (immutable config), `Transport`/`PendingCommand` (decoupling Protocols), logging, **`integration.py`** (the optional sub-package of another add-on), **`coexist.py`** (which add-on runs when several hold the bridge), **`paths.py`** (bpy data path syntax), **`values.py`** (bpy value → JSON), **`modes.py`** (static tables matching Blender: mode ↔ `bpy.context.mode` ↔ paint ↔ brush flag ↔ keymaps), **`editors.py`** (editors and their keymaps), **`pointer.py`** (editor under the mouse). | **Never** |
| **Context** | `context/` | Reads bpy. **`resolve`**: resolves any data path through `path_resolve` (area under the mouse for `area`, `space_data`…; one read-only call allowed). Dedicated gateways: `areas`, `brush_reader`, `keymap_reader`. | Yes (read only) |
| **Transport** | `transport/` | Threaded asyncio server: HTTP keep-alive (`http_routes`, single route table) + WebSocket (`server`, `protocol`, `ws_framing`). | **Never** |
| **Bridge** | `bridge/` | **`engine`**: the single main-thread loop (commands → read → publish). Op handlers (`handlers/`), `commands.py` that routes to them. | Yes (main thread) |
| **UI** | `ui/` | Input overlay in the 3D viewport, shortcut resolution. Its capture modal also tells `core/pointer` which editor is under the mouse. **Standalone.** | Yes |
| **Blender glue** | `preferences.py`, `operators.py`, `network_panel.py` | Preferences, debug operators, network panel. | Yes |
| **Assembler** | `__init__.py` | The **only** place that instantiates and wires objects (config → transport → executor → engine). | Yes |

---

## Dependency rules (structural invariants)

These rules are what keep the code testable and thread-safe. Breaking them introduces
subtle bugs (Blender crashes, modules that cannot be imported outside Blender).

1. **`transport/` NEVER imports `bpy`.** The server runs on a separate thread;
   touching `bpy` outside the main thread crashes Blender. The transport only handles
   already-converted JSON values (dicts published by the engine) and delegates every
   live read to the main thread through the *command queue*.

2. **`ui/` NEVER imports `transport/` or `bridge/`** (INV-UI-5). The overlay is a
   standalone feature: it receives its data through a simple injected callback
   (`push_command_result`), without coupling the UI to the network. It may however rely
   on the lower layers (`core/modes`, `context/keymap_reader`) so keymap knowledge is
   not duplicated.

3. **`core/` never imports `bpy`, and the other testable modules never do at module level.** This makes
   `core/`, `transport/`, `context/resolve`, `ui/keymap_resolver`,
   etc. **importable outside Blender** → testable with `pytest` without launching Blender.

4. **Imports that touch `bpy` happen *inside* functions**, not at the top of the
   module (except for intrinsically Blender modules such as `preferences.py`,
   `operators.py`, `ui/input_overlay.py`). See the docstring of [`__init__.py`](../blueberry/__init__.py).

5. **Only `__init__.py` assembles.** Layers do not instantiate each other; they
   receive their dependencies by injection. It is the only place that knows the
   whole graph.

6. **Nothing of the bridge imports an `integration` sub-package**, except through
   `core.integration.load_integration()`, which returns `None` in BlueBerry.
   `tests/test_integration.py` checks it. See [Integration](#integration).

---

## Threading model

Two threads coexist. **All the danger lies at their boundary.**

```
   MAIN THREAD (Blender / bpy)                   SERVER THREAD (asyncio)
   ──────────────────────────────               ────────────────────────
   • Engine.tick (ONE bpy.app.timers timer)      • HTTP keep-alive (HttpRouter)
       1. drain_commands → handlers → bpy        • WebSocket: one send task
       2. re-reads state if needed                 per client (latest state)
       3. publish(values)                        • heartbeat ping/pong
   • msgbus / depsgraph / pointer: flags         • command timeout (5 s)
   • UI (modal, draw handler, overlay)

            │   publish(values)         │
            │ ────────────────────────► │   (call_soon_threadsafe: main → server)
            │   drain_commands()        │
            │ ◄──────────────────────── │   (thread-safe queue: server → main)
            │   pending.resolve(result) │
            │ ────────────────────────► │   (call_soon_threadsafe: HTTP / WS reply)
```

- **A single timer.** `Engine.tick` runs every 4 ms when a client is connected or a
  command just went through (an idle tick costs < 1 µs), otherwise every 100 ms. It is
  what bounds command latency (~4 ms measured), not the network.
- **Inbound direction (commands).** The server creates a `PendingCommand` and queues it.
  The tick drains it, executes it, then `resolve` wakes the HTTP request or sends the
  WS `result`. If the timeout (5 s) expires first, the command is marked `cancelled`
  **before** the 503 reply and the tick never executes it. Once the tick has started it
  (`started`), there is no timeout anymore: a long script returns its real result.
- **Why a queue?** Because a command must touch `bpy` → it can ONLY run on the main
  thread. The queue is the only legal crossing.

---

## Outbound data flow: observed state → clients

```
  msgbus (mode, frame, brush…)  ─┐
  depsgraph_update_post          ├─► engine.mark_dirty()     (no read here)
  hovered view change            ┘   engine.mark_urgent()

  Engine.tick:
    read due? (command executed, new client/watch, urgent, dirty for
               ≥ 1/60 s, or periodic safety net 0.25 s)
      ├─ nobody observes anything      → nothing is read
      ├─ observed paths                → resolve.read_many(paths)  (a single area override)
      └─ changed?                      → transport.publish(values)

  Server: each client compares against the LATEST state it received
      → state, then changes (only the modified paths)
```

- Blender events read nothing: a burst of `depsgraph_update_post` during a stroke
  costs at most one read every 1/60 s.
- **Per-client coalescing.** A client has no queue of states: on each wake-up its send
  task computes the difference between the latest published state and the latest state
  it received. A slow client skips intermediate states but always ends on the latest
  one, and never blocks the others. One that stops reading altogether is disconnected once
  64 MiB of messages wait for it.
- After a `.blend` load, the engine re-subscribes msgbus (Blender clears the
  subscriptions) and republishes a full state.

---

## Inbound data flow: command → execution

```
  POST /command (server thread)                  (main thread)
  ┌───────────────────────────┐
  │ HttpRouter._command        │
  │   → _dispatch_op(op,params)│   (or WS `command` message)
  │   → PendingCommand + timer │──┐ enqueue
  └───────────────────────────┘  │
                                  ▼  queue.Queue (thread-safe)
                         Engine.tick (4 ms when active)
                           → drain_commands()
                           → CommandExecutor.execute(op, params)
                               → handler(params, ctx)  ── touches bpy ──►
                           → pending.resolve(result)
                                  │
        wakes the Future ◄────────┘ (call_soon_threadsafe)
        → JSON reply to the client
        → on_executed callback → UI overlay
```

- **`CommandExecutor`** ([bridge/commands.py](../blueberry/bridge/commands.py))
  routes `op → handler`, isolates exceptions (INV-7: never raises), notifies the UI.
- **`build_handlers`** ([bridge/handlers/__init__.py](../blueberry/bridge/handlers/__init__.py))
  merges the `HANDLERS` dicts of each module into one allowlist table
  `{op: handler}`. An op duplicated across two modules raises a `ValueError` (safeguard).
- Each family of ops lives in **its own module** under `bridge/handlers/` (`property.py` holds
  `property.set`, `property.adjust` and `property.get`; see [COMMANDS.md](COMMANDS.md)). The `_ops_run`, `_ops_query`, `_types_query` modules
  are **shared engines** (invocation/introspection) reused by several handlers
  (e.g. `brush.activate` and `menu.call` are *presets* of `_ops_run`; `_assets` finds the
  data-block of an asset reference for `asset.py`).

---

## Robustness invariants

The bridge must **never freeze or crash Blender**. Hence these rules (referenced in
code comments):

- **INV-3** — Only JSON values (published dicts, never mutated afterwards) cross
  the thread boundary.
- **INV-7** — No Blender callback (msgbus, timer, depsgraph, command) lets an
  exception escape: everything is `try/except` + log.
- **INV-UI-1** — The capture modal **always** returns `PASS_THROUGH` (it never
  swallows a user input).
- **INV-UI-2/6** — The draw callback reads `bpy.context.area/region` of the region
  being drawn, and only draws in the viewport under the mouse.
- **INV-UI-4** — On shutdown, the draw handler is removed **before** the modal is stopped.
- **INV-UI-5** — `ui/` imports neither `transport/` nor `bridge/`.
- **INV-UI-8** — `keymap_resolver` returns `None` on any exception.
- `resolve.read_many` **never raises**: an unreadable path is `null`.

---

## Life cycle (register / unregister)

[`__init__.py`](../blueberry/__init__.py) orchestrates setup and teardown:

**`register()`**: registers the classes (preferences, operators, those of an integration if there
is one, network panel) → `_start_bridge()`: reads the config, configures logging, creates the
transport, lets the integration add its messages to it, starts it, wires the `CommandExecutor` to
the UI overlay, installs the engine (timer + msgbus + handlers) → registers the UI → calls
`register()` of the integration.

**`unregister()`**: teardown in **strictly reverse** order, robust even if
`register` partially failed (`_safe_unregister_class`).

**`restart_server()` / `stop_server()`**: debug utilities (exposed by the
`bcb.start_server` / `bcb.stop_server` operators and the Network panel) to
restart/stop the bridge without disabling the add-on. They go through the same
`_stop_bridge()` / `_start_bridge()` as register/unregister: a restart resets
both the transport AND the engine.

---

## Integration

BlueBerry is the bridge alone. Another add-on can be **built on it**: the same `blueberry/`
package, taken as it is, with one more sub-package named `integration` and its own manifest (its
id, its name, its permissions). It is then another extension, with its own repository, its own
tests and its own releases. Nothing of it lives here.

The bridge reaches that sub-package in one place, `core/integration.py`, and only through five
functions it must offer:

| Function | Called | What for |
|---|---|---|
| `preferences_class()` | when the classes are registered | Its preferences, a subclass of `preferences.BridgeAddonPreferences`, registered instead of it. |
| `classes()` | same | Its other Blender classes. |
| `connect(transport)` | each time the server is created, before it starts | Add message types with `transport.handle`. |
| `register()` | after the bridge has started | Menus, timers… |
| `unregister()` | before the bridge stops | The reverse. |

**What an integration may use of the bridge.** Its imports are relative (`from ..core import …`),
like those of the bridge. These names are kept stable for it; changing one is a breaking change,
written in the CHANGELOG:

| Module | Names |
|---|---|
| root package | `server()` (the running `WebSocketTransport`, or None), `restart_server()`, `stood_down_reason()` |
| `preferences` | `BridgeAddonPreferences` (`draw_stood_down()`, `draw_settings()`) |
| `transport.server` | `WebSocketTransport.handle(kind, handler, on_disconnect)`, `.request(op, pick, fields, timeout)`, `.is_active` |
| `core.logging` | `get_logger` |
| `core.modes` | `BRUSH_MODE_FLAGS`, `CONTEXT_TO_MODE_SET`, `paint_attr_for_context_mode` |
| `core.values` | `to_json` |
| `core.coexist` | `addon_id`, `NAMES` |
| `context.brush_reader` | `asset_roots`, `brush_previews`, `preview_key`, `encode_preview` |

`tests/test_integration.py` checks that each of these names exists, and with
`tests/test_server_requests.py` it locks the loading and the two transport functions. The CI also runs the tests of the add-ons built on the bridge against the
sources about to be published (`downstream` job): a change here that breaks one stops the release.

**Messages.** `handle` adds a client → server message type, answered by a `result`; `request`
sends a message to one client and waits for its `result` (see
[API.md](API.md#messages-added-by-another-add-on)). The handler runs on the server thread, a
request is made from the main thread and blocks at most its timeout.

**Several add-ons that hold the bridge.** They are different extensions, and Blender lets them be
enabled together, as it lets the same one be installed from two repositories: two servers on the
same port, the same operators registered twice. `core/coexist.py` decides which one runs: an
add-on built on the bridge before BlueBerry, since it holds everything BlueBerry does. The others
stand down: they register their preferences alone, which say why. An add-on never disables another
one, not even one still installed under the old id `blender_context_bridge`: it stands down and
asks the user to remove it. `coexist.py` lists the ids it knows: add yours there.

**Building one.** `tools/build_release.py` and `tools/smoke_test.py` are also libraries: the
repository of the other add-on copies the bridge with `stage()`, adds its `integration/` and its
manifest, then calls `build()` and `write_repository()`. `smoke_test.py` reads the id of the
add-on in the .zip file and runs the checks of that add-on with `--check`.
[BananaDeck](https://github.com/JaiPasDBlaZz/BananaDeck) does all of this
(`scripts/build_addon.py` there).

---

## Going further

- Endpoint and protocol reference: [API.md](API.md)
- Command reference: [COMMANDS.md](COMMANDS.md)
- Extending the code (adding a command, a field, an endpoint): [CONTRIBUTING.md](CONTRIBUTING.md)
