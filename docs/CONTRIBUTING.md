# Contributing

This guide covers the development setup, the checks, the project conventions, **how to extend** the
bridge (add a command, expose a value, add an endpoint), and the CI and releases.

Required reading first: [ARCHITECTURE.md](ARCHITECTURE.md) — the layers, the
dependency rules and the invariants below follow from it.

Security problems are reported privately: see [SECURITY.md](../SECURITY.md).

---

## Development setup

### Python interpreter

The project has **no runtime dependency**: it runs in Blender's embedded
Python (3.11+). For tests/lint/types outside Blender, two options:

1. **Use Blender's Python** (recommended if no standalone Python is installed).
   It lives in the Blender installation, e.g.:
   `…/Blender/5.x/python/bin/python.exe`. It is a full Python 3.11+.
2. A system Python 3.11+, with the dev dependencies installed.

> The “pure” code (`core/`, `transport/`, `context/resolve`,
> `ui/keymap_resolver`, protocol, framing…) **never imports `bpy` at module level**,
> which makes it importable and testable **without launching Blender**. That is the whole point of the
> [dependency rules](ARCHITECTURE.md#dependency-rules-structural-invariants).

### Dev dependencies

```bash
python -m pip install pytest ruff mypy fake-bpy-module numpy
```

`fake-bpy-module` provides `bpy` stubs for mypy; `numpy`, shipped with Blender, is needed by the
tests of the brush previews.

---

## Tests, lint, types

```bash
python -m pytest         # unit tests, outside Blender
python -m ruff check .   # lint, as in the CI
```

Both must pass before a pull request: the CI runs them.

- **Tests**: in `blueberry/tests/`. They never import `bpy` at module level: they
  target the pure layers (data paths, protocol, framing, shortcuts, command
  dispatch, installer…). `conftest.py` adds the repository root to `sys.path`.
  A test server takes port 0, then `transport.port`: with a fixed port, two runs at once on the
  same machine would fail.
- **Ruff**: `line-length = 100`, rules `E, F, I, UP, B, ANN`; annotations (`ANN`) are not required
  in the tests. The code is not formatted with `ruff format`: do not run it on whole files, it would
  bury your change.
- **Mypy**: `python -m mypy .` is configured (`strict`, Python 3.11) but still reports errors, and
  the CI does not run it. Do not add new ones.

### In a real Blender

None of these touch your open Blender, its port (17112), your preferences or your last session:

```bash
# A bridge without a window, on port 17190 (BCB_PORT to change it), Ctrl+C to stop
python tools/serve_blender.py

# End-to-end checks and latency measurements, on a free port
python tools/bench_blender.py

# Install a built .zip in a throwaway profile, start it and query it, on a free port
python tools/smoke_test.py dist/BlueBerry-0.1.0.zip

# Any other test, with a window or not: the arguments are those of Blender
python tools/isolated_blender.py --factory-startup --python my_test.py
```

**Never launch `blender` directly for a test.** A Blender with a window replaces `quit.blend` in the
temporary folder when it quits: “Recover Last Session” then opens the test instead of your work. The
tools above give each Blender a temporary folder and a user folder of its own, deleted afterwards
(`isolated_env` in `tools/isolated_blender.py`, to use in any new script that launches Blender).

If the smoke test fails, everything Blender printed is kept next to the `.zip`, in
`<zip name>.smoke-<date>.log`.

---

## Conventions

Beyond style (ruff/mypy), the project enforces **structural invariants**. Following
them is what keeps the code testable and keeps Blender from crashing. Full details
in [ARCHITECTURE.md](ARCHITECTURE.md); in short:

- **`transport/` NEVER imports `bpy`** (it runs on another thread).
- **`ui/` NEVER imports `transport/` or `bridge/`** (self-contained overlay).
- **Imports that touch `bpy` are done *inside* functions**, not at the top of the module
  (except intrinsically Blender modules: `preferences.py`, `operators.py`,
  `ui/input_overlay.py`, panels).
- **Only `__init__.py` assembles** the objects (dependency injection).
- **Nothing outside `streamdeck/` imports it**, except through `core.variant.load_streamdeck()`: the
  vanilla variant ships without that folder. `tests/test_variant.py` checks it.
- **No Blender callback lets an exception propagate** (msgbus, timer, depsgraph,
  command): `try/except` + log (INV-7).
- **`resolve.read_many` never raises**: an unreadable path is `null`.
- **Published values are never mutated**: the engine hands plain JSON dicts to the server thread,
  which compares them with what each client last received (INV-3).

Docstrings: at the top of each module, state the **thread** involved and whether it touches
`bpy` (see the existing modules for the tone).

---

## Extending the bridge

### Adding a command

One family of ops = **one module** under `bridge/handlers/`. The dispatch engine does not need to
change.

1. Create `bridge/handlers/<family>.py`:

   ```python
   from __future__ import annotations
   from typing import Any
   from ...bridge.handlers._shared import CommandResult, HandlerContext, err, ok

   def my_handler(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
       """Describe the op + its params."""
       value = params.get("value")
       if value is None:
           return err(400, "required param: value")
       import bpy  # lazy import: touches bpy only at run time
       # ... act on bpy (we are on the main thread) ...
       return ok({"value": value})

   HANDLERS = {"family.action": my_handler}
   ```

   Imports inside the add-on are **relative**: installed as an extension, the package is called
   `bl_ext.user_default.bananadeck` (`…blueberry` for the vanilla variant).

2. Register the module in `bridge/handlers/__init__.py` (`_MODULES`). An op duplicated
   across two modules raises a `ValueError` at assembly (safeguard).
3. Reuse the **shared engines** when relevant: `_ops_run` (operator
   invocation), `_ops_query` / `_types_query` (introspection). `brush.activate` and
   `menu.call` are for instance *presets* of `_ops_run`.
4. Use `ctx.ensure_mode(...)` / `ctx.resolve_auto(params)` for the mode switch
   (see [COMMANDS.md](COMMANDS.md#automatic-mode-switch-mode--auto_mode)).
5. Return `ok({...})` / `err(code, msg)` — the codes (`200/400/404/409/500/503`) are mapped
   automatically to HTTP.
6. Test: add a case in `tests/test_commands.py` (dispatch is testable without
   Blender).
7. Document the op in [COMMANDS.md](COMMANDS.md), and add it to the table of the website
   (`BlueBerry/commands.html` in the [website repository](https://github.com/JaiPasDBlaZz/jaipasdblazz.github.io)).

### Exposing a new value to the client

1. **First: nothing to code.** Anything reachable through a bpy data path
   (`bpy.context…`, `bpy.data…`) can already be watched over WebSocket (`watch`) and read
   with `GET /paths` / `property.get`. Keep the ISO bpy name.
2. No custom name: if bpy only exposes the value through a **read function**,
   add it to `READ_ONLY_CALLS` (`core/paths.py`) so that it is written as in
   Python (see `from_space_view3d_mode`). Never a function that modifies anything.
3. If a change of this value triggers neither msgbus nor depsgraph, add a
   key to `_MSGBUS_KEYS` (`bridge/engine.py`); otherwise the periodic safety net (0.25 s)
   catches it.
4. Test (`tests/test_paths_values.py`); document in
   [API.md](API.md#data-paths).

### Adding an HTTP endpoint

1. Add a row to the `ROUTES` table (`transport/http_routes.py`): method, path,
   op, `kind` and the function that builds the `params` from the query string. The same
   table feeds the routing and `GET /capabilities`.
2. **Choose the `kind`**:
   - `static`: fixed data, served without `bpy` (add its computation in `HttpRouter._static`);
   - `live`: the `query.<x>` op is run on the main thread via the command
     queue. Create the op as above if needed.
3. `transport/` must **never** import `bpy`: every live read goes through the
   queue.
4. Document in [API.md](API.md), and add it to the table of the website
   (`BlueBerry/api.html` in the [website repository](https://github.com/JaiPasDBlaZz/jaipasdblazz.github.io)).

---

## CI and releases

`.github/workflows/ci.yml` runs when a release is published, and only then: neither a push nor a
pull request starts it. It can be started by hand from the Actions tab, to check before a release.
It:

1. runs the tests and the lint on Linux, Windows and macOS with Python 3.11, the one in Blender 5.0,
   and on Linux with Python 3.13, the one in Blender 5.3;
2. on each system, builds BlueBerry, the vanilla variant, with Blender 5.0.1, then installs and
   starts it; the same on Linux with Blender 5.3.1;
3. on a release, attaches the `.zip` file built with Blender 5.3.1 to it, if everything passed,
   and makes it the latest release.

To change a Blender version, update its archive, SHA-256 and executable in the matrix of `ci.yml`,
and in the `addon` job of BananaDeck's `ci.yml`.

The release of this repository holds BlueBerry and nothing else. The BananaDeck add-on, the
streamdeck variant, is built from these sources by the CI of BananaDeck, which checks out the tag
of the same version here, builds both variants to check that their common files are identical,
embeds its plugin package, and attaches the add-on to its own release. Nothing starts the CI of
another repository.

**To publish a version**, run `python3 scripts/release.py <version>` in the clone of BananaDeck:
it publishes both repositories in order and waits for each CI (see
[its guide](https://github.com/JaiPasDBlaZz/BananaDeck/blob/main/CONTRIBUTING.md#ci-and-releases)).
Only the changelogs are written by hand. The steps it follows:

1. Bump the version, see [Changing the version](#changing-the-version).
2. Add it to [CHANGELOG.md](../CHANGELOG.md).
3. Publish the GitHub release, tagged `v<version>`, with **Set as a pre-release** ticked. The CI
   attaches two files to it: `BlueBerry-<version>.zip`, and the same `.zip` under a name without
   the version, `BlueBerry.zip`. Then it makes the release the latest one. Until then, and if the
   CI fails, the previous release stays the latest, and the download links of the websites never
   answer 404. A release published without the pre-release mark works too, but those addresses
   answer 404 until the CI has finished.
   By hand, without the CI: `python tools/build_release.py --variant vanilla`, copy the `.zip`
   file under its short name, then `gh release upload <tag> dist/*.zip`.
4. Publish the release of BananaDeck with the same tag, the same way, at the same time or after:
   its CI needs this tag to build the BananaDeck add-on, and waits for it up to half an hour.

The websites need nothing: their download links are
`https://github.com/JaiPasDBlaZz/BlueBerry/releases/latest/download/BlueBerry.zip` for BlueBerry and
`https://github.com/JaiPasDBlaZz/BananaDeck/releases/latest/download/BananaDeck-addon.zip` for
BananaDeck, which GitHub answers with the files of the latest release.

### Changing the version

**Every publication gets a new, higher number**, the same in BlueBerry and BananaDeck, even when
only one of them changed. “Install everything” only compares version numbers: a plugin published
again under the same number is never offered to those who already have it.

Change all of these together, in one commit:

| File | Where | Format |
|---|---|---|
| `blueberry/blender_manifest.toml` | `version` | `"0.1.0"` |
| `pyproject.toml` | `version` | `"0.1.0"` |
| `uv.lock` | `version` of `blueberry`, updated by `uv lock` | `"0.1.0"` |
| BananaDeck: `plugin/jaipasdblazz.banana-deck.sdPlugin/manifest.json` | `Version` | `"0.1.0.0"` |
| BananaDeck: `Cargo.toml`, and `Cargo.lock` updated by `cargo build` | `version` | `"0.1.0"` |

`tools/build_release.py` reads the version in `blender_manifest.toml` and refuses to embed a plugin
package of another version; nothing checks the others.
To find what is left, search for the old number: `git grep -nF 0.1.0`.

**The installer never goes back to an older version** (`is_update` in
`streamdeck/installer/plan.py`):

- versions are ordered like semver: `0.10.0` is newer than `0.9.0`, `0.2.0-beta.1` is older than
  `0.2.0`, and `0.1.0.0` equals `0.1.0`;
- an installed plugin that is the same or newer is up to date, and kept. This also holds for a
  downloaded release, whose version is only known after the download;
- a package whose version cannot be read never replaces an installed plugin;
- “Build from source” installs the same version again, but refuses older sources.

So a bad release is fixed by publishing a higher number, not by putting the previous one back.

The BlueBerry website is in the [website repository](https://github.com/JaiPasDBlaZz/jaipasdblazz.github.io), folder `BlueBerry/`: static
pages that sum up the `.md` files of `docs/`, which stay the reference. When you change one, change
its page there too.

---

## Life cycle & debugging

- Enabling/disabling the add-on (re)assembles everything via `__init__.py` (`register`/`unregister`).
- To restart the server without disabling the add-on: `bcb.start_server` /
  `bcb.stop_server` operators, or the buttons of the **N ▸ BlueBerry ▸ Network** panel.
- The log level is set in the add-on preferences (`log_level`).

See [ARCHITECTURE.md § Life cycle](ARCHITECTURE.md#life-cycle-register--unregister).
