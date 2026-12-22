<p align="center"><img src="assets/extensions-platform/featured.png" alt="BlueBerry: the live context, in bpy's own words. A local WebSocket and HTTP server for Blender's Python API: read what changes, send commands." width="100%"></p>

# BlueBerry

**Drive Blender from anything.** BlueBerry is a Blender add-on that lets any program on your
computer **read what happens in Blender, live**, and **send it commands**: a script, a terminal, a
control surface, a web page you allow, another editor.

It does not invent a new language. It speaks Blender's own Python API (`bpy`): what you would type
in Blender's Python console is what you send and what you receive.

```
mode                                 ->  "SCULPT"
tool_settings.sculpt.brush.size      ->  70
bpy.data.objects["Cube"].location    ->  [0.0, 0.0, 0.0]
```

It started as BlenderBridge. It became BlueBerry, because the monkey needs feeding.

## Contents

- [What you can do with it](#what-you-can-do-with-it)
- [Try it in two minutes](#try-it-in-two-minutes)
- [How it works](#how-it-works)
- [Installation](#installation)
- [In Blender](#in-blender)
- [Security](#security)
- [Documentation](#documentation)
- [Contributing and community](#contributing-and-community)
- [Built with BlueBerry: BananaDeck](#built-with-blueberry-bananadeck)
- [License](#license)

---

## What you can do with it

Anything that can open a local connection can talk to Blender. A few ideas:

- **Buttons and knobs.** Put Blender on a macro pad, a MIDI controller or a Stream Deck: one key
  switches to Sculpt Mode, a knob changes the brush size, another key opens a menu or plays a
  shortcut.
- **A display that follows you.** Watch the mode, the active tool, the editor under the mouse, the
  current frame or any property, and show them somewhere else: a second screen, a stream overlay,
  the keys of a controller that change with the mode.
- **Scripts from outside Blender.** Run operators and set properties from a terminal, a shell
  script or your code editor, in the Blender that is already open, without restarting it.
- **Your own tools.** A panel in a web page, a companion app, a link with another program: ask
  Blender for its brushes and their previews, its objects, its operators and their parameters, its
  menus, its shortcuts and its editors, then act on them.

What a client can do:

| | |
|---|---|
| **Read** | Any property of `bpy.context` or `bpy.data`, on demand or live. |
| **Watch** | A list of data paths: the client receives the current values, then only what changes. |
| **Command** | Switch mode, run any operator, set or adjust a property, pick a brush, make an object active, apply a material, add an object or a node group from an asset library, open a menu, play a shortcut. |
| **Discover** | Brushes, objects, operators, menus, shortcuts of the current mode, editors, and what this version of the server supports. |
| **Run a script** | A Python file of your computer, only once you allow it in Blender. |

---

## Try it in two minutes

[Install the add-on](#installation), open Blender, and keep it open. Nothing else to install.

**1. Read Blender from your web browser.** Paste this in the address bar:

```
http://localhost:17112/paths?paths=mode,scene.frame_current,active_object.name
```

```json
{"status":"ok","code":200,"result":{"values":{"mode":"OBJECT","scene.frame_current":1,"active_object.name":"Cube"}},"op":"query.paths","api_version":"0.1"}
```

**2. Feed the monkey from a terminal.** `curl` comes with Windows and macOS, and with most Linux
systems:

```bash
curl -X POST http://localhost:17112/command -H "Content-Type: application/json" -d '{"op": "operator.run", "params": {"idname": "mesh.primitive_monkey_add", "mode": "OBJECT", "execute": true}}'
```

Suzanne appears in your scene. Move her up, as you would write `active_object.location[2] = 2`:

```bash
curl -X POST http://localhost:17112/command -H "Content-Type: application/json" -d '{"op": "property.set", "params": {"path": "active_object.location[2]", "value": 2}}'
```

In the Windows Command Prompt, put the JSON in double quotes and write `\"` for the quotes inside.

**3. Do the same from a script.** Plain Python, no package to install. Run it from a terminal, not
from Blender's own console:

```python
import json
from urllib.request import Request, urlopen

URL = "http://localhost:17112"


def command(op, **params):
    body = json.dumps({"op": op, "params": params}).encode()
    request = Request(f"{URL}/command", body, {"Content-Type": "application/json"})
    return json.load(urlopen(request))["result"]


command("operator.run", idname="mesh.primitive_monkey_add", mode="OBJECT", execute=True)
for frame in range(1, 25):
    command("property.set", path="scene.frame_current", value=frame)
    command("property.set", path="active_object.rotation_euler[2]", value=frame / 4)
```

**4. Follow Blender live.** Open a WebSocket on `ws://localhost:17112` and say what you watch:

```json
{ "type": "watch", "id": 1, "paths": ["mode", "active_object.name"] }
```

The server answers with the current values, then sends each change, and nothing else:

```json
{"type":"state","seq":0,"values":{"mode":"OBJECT","active_object.name":"Suzanne"}}
{"type":"changes","seq":1,"values":{"mode":"EDIT_MESH"}}
```

In Python, with the [`websockets`](https://pypi.org/project/websockets/) package:

```python
import asyncio
import json

from websockets import connect


async def main():
    async with connect("ws://localhost:17112") as blender:
        await blender.send(json.dumps({"type": "watch", "id": 1, "paths": ["mode", "active_object.name"]}))
        async for message in blender:
            print(message)


asyncio.run(main())
```

Commands go over the same connection:

```json
{ "type": "command", "id": 2, "op": "mode.set", "params": { "mode": "SCULPT" } }
```

**Want to click instead?** [`Client-web-v2/`](Client-web-v2/README.md) is a small web page to watch
values and send commands by hand. It needs Node.js, and the page must be
[allowed in Blender](#in-blender) first.

---

## How it works

```
┌──────────────┐   watched values, live (WebSocket)   ┌───────────────────┐
│   Blender    │ ───────────────────────────────────► │  Your client      │
│  + BlueBerry │   answers on demand (HTTP)           │  (script, web     │
│              │ ◄─────────────────────────────────── │   page, device…)  │
└──────────────┘   commands (WebSocket or HTTP)       └───────────────────┘
```

The add-on starts one local server inside Blender, on `localhost:17112`, used in two ways:

| Channel | Address | Use |
|---|---|---|
| **WebSocket** | `ws://localhost:17112` | The client watches the data paths it wants and only receives what changes. It sends its commands over the same connection. |
| **HTTP** | `http://localhost:17112` | Reads on demand (data paths, brushes, objects, operators, menus, shortcuts…) and commands with `POST /command`. |

**The names are Blender's own.** A data path is written as in Blender's Python console, and modes,
operators, menus, tools and editors keep their `bpy` identifiers. Only the vocabulary of the server
itself is new, such as the command name `mode.set`. The full list is in
[API.md § Names](docs/API.md#names-bpy-or-bridge).

Commands run on Blender's main thread, where Blender runs your clicks and shortcuts.

---

## Installation

You need **Blender 5.0 or later**. BlueBerry needs nothing else: no other program, no account, no
internet connection.

1. Download [`BlueBerry-0.1.0.zip`](https://jaipasdblazz.github.io/BananaDeck/downloads/BlueBerry-0.1.0.zip).
2. Drag the `.zip` into the Blender window and confirm. It is a Blender extension: do not unzip it.

The server starts as soon as the add-on is enabled.

### Updates

Blender offers the new versions itself, in **Preferences ▸ Get Extensions**, with an **Update**
button and a notice in the status bar. It needs **Allow Online Access** (Preferences ▸ System ▸
Network).

An add-on installed from a `.zip` file is in a place Blender never updates. The preferences of
BlueBerry say so, with a **Get updates from Blender** button: it adds the
releases of this repository to Blender
(`https://github.com/JaiPasDBlaZz/BlueBerry/releases/latest/download/index.json`), installs the
add-on from them, keeps your settings and removes the copy that came from the file. A window
lists this before you confirm. You can also add that repository yourself under **Get Extensions ▸
Repositories ▸ + ▸ Add Remote Repository**.

The add-on never checks for a new version or downloads one by itself: Blender does.

### From the sources

To build the `.zip` yourself, you need Python 3.11+ and Blender:

```bash
python tools/build_release.py --variant vanilla
```

The file is written to `dist/`. Or copy or link `blueberry/` into Blender's classic add-ons folder
(`scripts/addons/` in Blender's configuration folder) and enable it. More in
[CONTRIBUTING.md](docs/CONTRIBUTING.md).

---

## In Blender

**Sidebar of the 3D View (N), BlueBerry tab**

- **Network**: server state, number of WebSocket clients, **Start**, **Restart** and **Disable**
  buttons.
- **Input Overlay**: shows or hides the overlay. It draws in the 3D View the keys you press and the
  commands received by the server, each with the matching Blender shortcut. Handy to record a
  tutorial, or to see what your client really sends.

**Preferences ▸ Add-ons ▸ BlueBerry**

| Setting | Default | Role |
|---|---|---|
| Allow clients to run scripts | off | Lets a client run a Python file of this computer. See [Security](#security). |
| Host | `localhost` | Address the server listens on. |
| Port | `17112` | Port of the server. |
| Log Level | Info | Detail of the messages in Blender's console. |
| Mode auto-switch (commands) | on | A command that names a mode switches Blender to it first. Off: the command is refused with `409`. |
| Allowed web origins | empty | Web pages allowed to use the server, comma separated (for the test web client: `http://localhost:5173`). Empty: none. |

**Allow clients to run scripts** applies at once. The other changes take effect when the server
restarts (**Network ▸ Restart**).

On Linux, the messages of the add-on go to the terminal that started Blender, or to the journal
when Blender was started from the desktop: `journalctl --user -b | grep blueberry`.

---

## Security

> ⚠️ **Full control.** A client can run any `bpy.ops` operator and write any property, including
> destructive ones. BlueBerry is made for **local use**: it listens on `localhost` and refuses web
> pages.

- **Local only.** The server listens on `localhost`: other computers cannot reach it.
- **Web pages are refused.** **Allowed web origins** is empty by default, so no web page can use
  the server. A browser sends an `Origin` header with its cross-site requests: any origin outside
  the list gets a `403`, over HTTP and WebSocket. So does a request without `Origin` that the
  browser marks as coming from another page. `POST /command` also requires
  `Content-Type: application/json`, and a `Host` header that does not name this computer is refused
  (protection against *DNS rebinding*).
- **Scripts are off until you allow them.** Running a Python file (`script.run`) is refused with a
  `403` until you tick **Allow clients to run scripts** in the preferences of the add-on.
- **Local programs are trusted.** There is no password: a program running on this computer can run
  any operator. Such a program already has access to your files.
- **Keep the server on `localhost`.** Listening on another address gives the same control to
  anyone who can reach it. On all interfaces (`0.0.0.0`), the `Host` check is off too. If you need
  it, protect the port yourself (firewall, VPN, authenticated proxy).

Found a way around this? Please report it privately: see [SECURITY.md](SECURITY.md).

---

## Documentation

| Document | Content |
|---|---|
| [docs/API.md](docs/API.md) | WebSocket protocol and HTTP endpoints. **Start here to write a client.** |
| [docs/COMMANDS.md](docs/COMMANDS.md) | Every command, its parameters and its errors. |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Layers, threads, invariants. **Start here to change the add-on.** |
| [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) | Development setup, checks, how to add a command, CI and releases. |
| [docs/STREAMDECK.md](docs/STREAMDECK.md) | The Stream Deck ready variant built from this repository. |
| [CHANGELOG.md](CHANGELOG.md) | What each version contains. |

A running server also describes itself: `http://localhost:17112/capabilities` lists its endpoints
and its commands.

---

## Contributing and community

BlueBerry is free and open source, and made to be shared: use it, read it, change it, build your
own thing on it. Questions, ideas, bug reports and pull requests are welcome.

- **Talk**: come and show what you make on [Discord](https://discord.gg/JpmWuTXefY).
- **Report a bug or ask for something**: [open an issue](https://github.com/JaiPasDBlaZz/BlueBerry/issues).
- **Change the code**: [CONTRIBUTING.md](docs/CONTRIBUTING.md) explains the setup, the checks and
  how to add a command.

```
BlueBerry/
├── blueberry/        # The add-on (see docs/ARCHITECTURE.md)
├── Client-web-v2/    # Web page to try the server (React, TypeScript)
├── tools/            # Build, smoke test, test server, benchmark
├── assets/           # Logo sources: read by no code
└── docs/             # Documentation
```

---

## Built with BlueBerry: BananaDeck

I wrote BlueBerry because I needed it for a project of my own:
[**BananaDeck**](https://github.com/JaiPasDBlaZz/BananaDeck), a Stream Deck plugin for Blender
([website](https://jaipasdblazz.github.io/BananaDeck/)).

The Stream Deck follows what you do: its page changes with the mode (Object, Edit, Sculpt…) and
with the editor under the mouse (Shader Editor, Timeline, Graph Editor…), the keys show live
values such as the active brush and its size, and a right-click on a tool, an operator, a property,
a brush or a menu in Blender puts it on a key.

All of it goes through what you have read on this page: BananaDeck watches data paths over the
WebSocket and sends commands, like any other client. BlueBerry does not need it, and you do not
need a Stream Deck: it is one example of what can be built on BlueBerry. I would love to see yours.

The Blender side of BananaDeck is built from this repository, as a second extension:
[docs/STREAMDECK.md](docs/STREAMDECK.md).

<!-- Donations are hidden for now: take the comment marks away to show this section again.
## Support

BlueBerry is free and open source. If it helps you, you can
[buy me a coffee](https://buymeacoffee.com/JaiPasDBlaZz).
-->

## License

GPL-3.0-or-later, see [LICENSE](LICENSE).

The logos are in the public domain (CC0 1.0, see [LICENSE-CC0.txt](LICENSE-CC0.txt)): the list is
in [assets/README.md](assets/README.md).

Blender is a registered trademark of the Blender Foundation; Stream Deck and Elgato are trademarks
of Corsair. This project is not affiliated with either.
