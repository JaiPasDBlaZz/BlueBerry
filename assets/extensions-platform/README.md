# Listing on extensions.blender.org

What to send to <https://extensions.blender.org/submit/> to publish **BlueBerry** (the vanilla
variant, `dist/BlueBerry-<version>.zip`). The BananaDeck variant cannot go there: it holds compiled
programs and an installer, which the [terms](https://extensions.blender.org/terms-of-service/)
forbid (3.6, 5.1, 5.2). The name, the tagline, the tags, the license and the permissions come from
`blender_manifest.toml`: the form does not ask for them.

## Files

| File | Use |
|---|---|
| `icon.png` | Icon, 256 × 256. The logo, from `assets/logo/blueberry.svg`. |
| `featured.png` | Featured image, 1920 × 1080. |
| `preview-input-overlay.png` | Preview: the input overlay in the 3D View. |

Still to add, taken in your own Blender: a preview of the **Network** panel (3D View ▸ **N** ▸
**BlueBerry**) and one of the preferences. No Blender logo in an image made for the listing (terms
2.2); a plain capture of the interface is fine.

`icon.png` and `featured.png` are CC0, like the logo (see [../README.md](../README.md)). The
preview is a capture of Blender's interface, which is Blender's own.

## Description

Paste this in the **Description** field (Markdown).

```markdown
BlueBerry starts a small server inside Blender, on your own computer, and speaks Blender's own
Python names (`bpy`). Any program you write or use can then **read what happens in Blender, live**,
and **send it commands**: a script, a web page you allow, a control surface, another editor.

**What you get**

- **Live values over WebSocket.** A client names the data paths it wants, written as in the Python
  console (`mode`, `scene.frame_current`, `tool_settings.sculpt.brush.size`), and only receives
  what changes.
- **Answers over HTTP.** Data paths, brushes with their previews, operators and their parameters,
  menus, shortcuts, editors.
- **Commands.** Switch mode, run an operator, set a property, pick a brush, open a menu.
- **A Network panel** in the sidebar of the 3D View (N ▸ BlueBerry): address, state, connected
  clients, start and stop.
- **An input overlay** that shows the keys you press and the operator they ran, for screencasts.

**Try it in one minute**, with nothing else installed. Enable the add-on, then in a terminal:

    curl "http://localhost:17112/paths?paths=mode,active_object.name"

**Safe by default**

- The server listens on `localhost` only, and never connects to the internet.
- Web pages are refused unless you name their address in the preferences.
- Running a Python file for a client is off until you tick **Allow clients to run scripts**.

A client can run any operator: only let programs you trust talk to it. The full API is in the
documentation linked on this page.
```

## Release notes

```markdown
First public version: live values over WebSocket, reads and commands over HTTP, Network panel,
input overlay.
```

## What a reviewer may ask

- **Network permission.** The add-on opens a server on `localhost` and makes no outgoing
  connection itself.
- **Updates.** Installed from this platform, the add-on is updated by the platform and shows
  nothing more. Only a copy installed from a `.zip` file shows **Get updates from Blender**
  (`updates_ui.py`): after a confirmation that lists it, and only with `bpy.app.online_access`,
  it adds the author's repository to Blender's own list and asks Blender to install the add-on
  from it. Blender does the download; the add-on never fetches or runs remote code. If reviewers
  prefer the platform build without it, the file and its two call sites can be left out.
- **Files permission.** It reads brush asset libraries to list brushes and their previews, and
  runs a `.py` file a client names, only once the user has ticked **Allow clients to run scripts**
  (off by default, `preferences.py`). The file is already on the computer: no code is downloaded
  (terms 5.1). `operator.run` refuses `script.python_file_run` and `script.execute_preset` while
  the box is unticked.
- **External component (terms 5.2).** Nothing has to be downloaded: the panel, the overlay and the
  whole HTTP API work with a browser or `curl`. Clients are separate programs that choose to use it.
- **Other add-ons.** It never enables, disables or changes another add-on. When BananaDeck, which
  holds the same bridge, is enabled too, BlueBerry registers its preferences alone and says why
  (`core/coexist.py`).
- **`sys.modules` in `__init__.py`.** `_purge_cached_submodules` only removes this add-on's own
  submodules (names starting with its `__name__`), so that an update without restart does not mix
  old and new code. It inserts nothing and touches no other name.
- **No wheels, no binary, no asset**: the zip is Python files and the manifest.

## Before you submit

1. The repository is public: `website` and `support` of the manifest point to it.
2. `python tools/build_release.py --variant vanilla`, then `python tools/smoke_test.py
   dist/BlueBerry-<version>.zip`.
3. Install the zip in your own Blender with **Install from Disk** and try it once.
4. Sign in with your Blender ID, upload the zip, fill the description, the images and the release
   notes, and send it for review. Answers to reviewers go in the
   [approval queue](https://extensions.blender.org/approval-queue/).
