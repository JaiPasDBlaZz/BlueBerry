# Changelog

## 0.1.3 (2026-12-24)

BlueBerry is the bridge, and nothing else. Nothing changes in the protocol, the commands or the
settings.

- **The Stream Deck part has left this repository.** The BananaDeck add-on is still this bridge
  with its own part added, but that part, its tests, its build and its documentation are now in
  [BananaDeck](https://github.com/JaiPasDBlaZz/BananaDeck). What was said here about it, and what
  is planned for it, is in its changelog from now on.
- **An add-on can be built on the bridge.** It adds a sub-package named `integration` and its
  own manifest: see [Integration](docs/ARCHITECTURE.md#integration). The names it may use are
  listed there and kept stable. The CI runs the tests of BananaDeck against the bridge before a
  release.
- **The server takes message types from such an add-on** (`handle`, `request`): see
  [Messages added by another add-on](docs/API.md#messages-added-by-another-add-on). BlueBerry
  alone only knows `watch` and `command`: the `deck_slots`, `deck_add`, `profile_install` and
  `plugin_settings` messages are now those of BananaDeck, unchanged on the wire. BlueBerry alone
  answers them with an `error` message, as it does for any type it does not know.
- `tools/build_release.py` builds BlueBerry only (no more `--variant`), and with
  `tools/smoke_test.py` it can be used from the repository of another add-on.

## 0.1.2 (2026-12-22)

First version under the name BlueBerry. Version numbers restart here: they now follow those of
the BlendMyDeck plugin, since renamed [BananaDeck](https://github.com/JaiPasDBlaZz/BananaDeck).
Versions 0.1.0 and 0.1.1 were withdrawn: this one holds all they had.

### Since 2023-09-01

- The releases of this repository hold BlueBerry alone: `BlueBerry.zip`, and the same file with
  the version in its name. The BananaDeck add-on is in the releases of
  [BananaDeck](https://github.com/JaiPasDBlaZz/BananaDeck/releases/latest), with the Stream Deck
  plugin.
- BlueBerry holds no update code, as [extensions.blender.org](https://extensions.blender.org)
  asks: Blender updates it from where it was installed.
- **Updates of BananaDeck come from Blender.** Each GitHub release of BananaDeck is an extensions
  repository. BananaDeck installed from a `.zip` file shows **Get updates from Blender** in its
  preferences: the repository is added to Blender, the add-on is installed from it with your
  settings, and Blender then offers each new version in **Get Extensions**. The add-on itself
  never checks or downloads an update. A BananaDeck 0.1.0 that was handed over to Blender reads
  the releases of this repository, where it finds nothing newer: install 0.1.2 from its `.zip`
  file once.
- After an update of the add-on, the preferences say when it brings a newer Stream Deck plugin than
  the one installed, and the button reads **Update the Stream Deck plugin**.
- `tools/build_release.py --repository <folder>` writes that repository, and refuses a plugin
  package whose version is not the one of the add-on.
- **Scripts are off by default.** A new preference, **Allow clients to run scripts**, must be ticked
  once before a **Run custom script** key (`script.run`) works. Until then the bridge answers `403`.
- BananaDeck and BlueBerry are now two extensions (`bananadeck` and `blueberry`). Remove the old
  add-on before installing the new one. If both are enabled, BananaDeck runs and BlueBerry says in
  its preferences that it stands down. The add-on no longer disables another add-on.
- With **Allow Online Access** off, the installer no longer downloads Rust, and builds with
  `cargo --offline`.
- With OpenDeck, **Export an OpenDeck profile for OpenDeck** saves a profile as a `.zip` of its
  pages, icons included, for another computer with OpenDeck. **Install** reads it, and now keeps
  the keys that only exist in OpenDeck when the pages go to OpenDeck.
- **Share pages with the community** has a **Format** menu: a `.streamDeckProfile`, or a `.zip`
  of OpenDeck pages, with the same author, license and scripts. **Install pages someone shared**
  shows who made the pages of such a zip too.
- Pages: new row **Sculpt: Mask Tools** in the modes, for page 40 of the plugin (**Sculpt Mask**),
  shown in Sculpt Mode while the Mask brush or a mask tool is active. A page you make can be shown
  for it too. Pages made with **New page** are now numbered from 41.
- `script.run` takes a `mode` or an `editor`: the script runs in that mode, or in an open editor of
  that kind. Without them it now runs in the editor under the mouse (it was always a 3D View), and
  still in a 3D View when the mouse is nowhere known.
- **Install** and **Install pages someone shared** now show the `.streamDeckProfile` files in the
  file browser (they were all hidden), and also open a `.zip` of pages made for OpenDeck, such as
  the OpenDeck download of the website.
- With OpenDeck, installed pages now **follow the Blender mode** by default: they go in the “Blender”
  profile instead of a separate one that the deck never showed. The pages they replace are kept in a
  backup folder.
- **Share pages with the community** makes a file of the pages you choose, with your name, under
  the CC BY 4.0 license. The scripts run by the keys go with it; the paths of your computer do not.
- **Install pages someone shared** shows who made them. Scripts are shown first, and installed only
  if you say so: otherwise the keys that run them are left out.
- The Stream Deck ready variant is now named **BananaDeck** (it was BlendMyDeck), like the plugin. With
  OpenDeck, **Install everything** moves the keys and settings of the old plugin to the new one, after
  a backup. With the Elgato app, uninstall the old plugin: the new one brings its profiles.

### Bridge

- WebSocket protocol 0.1: watch any bpy data path, receive only what changes, send commands over the
  same connection.
- HTTP endpoints for data paths, brushes and their previews, objects, modes, editors, menus,
  operators, shortcuts and radial controls.
- Commands: modes, operators, properties, brushes, menus, shortcuts, and `script.run` to run a
  Python file as a single undo step.
- `material.apply`, `object.add` and `node_group.add` use an asset of a library or a data-block of the
  open file.
- The editor under the mouse is known to clients, and an operator can run in a chosen editor.
- Web pages are refused unless their origin is allowed.

### Add-on

- Two variants built from the same code: **Stream Deck ready** and **vanilla**.
- **Install everything**: installs the Stream Deck plugin and its pages from Blender, with a choice
  of the Stream Decks (OpenDeck).
- **Add to deck**: right-click in Blender to fill a Slot key of the Stream Deck. Works for tools,
  operators, properties, menus, brushes, materials, objects and node groups, also in the Asset
  Browser. With several Stream Decks, the Slots are grouped by deck.
- **Profiles**: export the profile in use from OpenDeck to the Elgato app or the other way round, and
  install it there with a choice of the pages.
- **New page** (OpenDeck): add a page and connect it to Blender modes and editors.
- **Choose decks and pages**: an assistant, shown by **Install everything** (OpenDeck) and in the
  preferences, to choose the Stream Decks and the pages of each one. The preferences list the pages
  of each deck, to take one away or change the modes and editors that show it. In a mode or an editor
  whose page is left out, the deck keeps the page it shows. **Pages follow** chooses what changes the
  page: the modes only, or the modes and the editor under the mouse.
- **Install everything** is in the preferences only, no longer in the sidebar of the 3D View.
- **First installation assistant**: the first time the add-on runs on a computer (not after an
  update), an assistant opens by itself in the Preferences window, which a missed click does not
  close: Hello, the Stream Decks, the pages of each one, then the installation, shown while it
  runs. The window closes by itself at the end. With the Elgato app the Stream Decks are only known
  once the plugin runs: they are chosen right after the installation, in the same window. The
  progress of an installation is also shown in the status bar. **Open the first installation
  assistant** (Advanced) shows it again.
- Keys and settings of the old `com.jaipasdblazz.b3d-st` plugin are moved to
  `jaipasdblazz.blend-my-deck` (OpenDeck), with a backup.
- License: GPL-3.0-or-later.

### Fixes

- **Add to deck** accepts the brushes shipped with Blender. Only those of your own library worked.
- Opening a menu, a pie or a panel in a Blender without a window (`blender -b`) gets a `409` instead
  of crashing Blender.
- A path with a parenthesis in a name (`objects["Cube (1)"]`) is no longer taken for a call.
- Multi-value enums (`tool_settings.snap_elements`) can be set, and passed to an operator.
- `GET /keymap` gives the settings of macros (Ctrl+R, Extrude…): their command can be sent back.
- File names that are not UTF-8 and JSON nested too deeply no longer leave the client without reply.
- Restarting the server no longer keeps the old update loop, nor leaves a server running when it is
  stopped right after its start.
- Requests that a browser marks as coming from another page are refused even without `Origin`. A
  client that never reads its messages is disconnected, and empty WebSocket fragments are limited.
- Listening on an IPv6 address no longer refuses every client.
- A request with two different `Host` or `Origin` headers is refused.
- `GET /keymap` gives the modifiers as booleans, as documented (they came out as `"1"` and `""`),
  with a new `any` field. Shortcuts that accept any modifier are found by `keymap.run`.
- Grease Pencil sculpt and weight brushes of a user library get their mode (it was `UNKNOWN`).
- Point Cloud Edit mode is recognized (`EDIT_POINTCLOUD`).
- `operator.run` answers `400`, not `500`, when the operator refuses its arguments.
- `object.set_active` takes the current object back to Object mode before changing object.
- `mode.set` answers `400` to a `mode` that is not a string.
- Activating a Grease Pencil brush in a Blender without a window gets a `409` instead of crashing
  Blender.
- **Allowed web origins** is empty by default: no web page can use the bridge until you add its
  origin. The test web client needs `http://localhost:5173` there.
- **Install everything** never replaces the installed plugin by an older version.
- Cancelling **Install everything** stops at once, even during a silent build or a stalled download,
  and leaves nothing half installed.
- The Stream Deck installer puts the old plugin back if the copy fails, and checks again that
  OpenDeck is closed before a step that could empty your pages.

### Removed

Nothing uses them anymore, and the numbering of the protocol restarts at 0.1:

- the older WebSocket protocol 1.2 (`context_update` messages, `?fields=`);
- the fixed context snapshot: `GET /context`, `GET /context/live` and `query.context`. Watch data
  paths, or read them with `GET /paths`;
- the installer of the old Node.js plugin and `build_release.py --legacy-plugin-repo`.

### Development

- CI: tests, then both variants built, installed and started in Blender, on Linux, Windows and
  macOS.
- The build fails if the common files of the two variants differ.
