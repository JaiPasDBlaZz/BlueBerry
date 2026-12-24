# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install a built .zip in a throwaway Blender profile, start it and query it.

    python tools/smoke_test.py dist/BlueBerry-<v>.zip [--blender <path>] [--check <file.py>]

The user's Blender profile is not touched, and the server listens on a free port: an open
Blender, a client on the usual port (17112) or another run is not disturbed. Exit code 0 if
everything works.

The .zip file may be an add-on built on the bridge (`blueberry/core/integration.py`): its id is
read from its manifest. `--check` names a Python file run inside Blender while the add-on is
enabled, for what that add-on adds: it gets `MODULE` (the name of the add-on's package) and
`addon` (the package). Otherwise, everything Blender
printed (and its crash report) is printed and kept next to the .zip: `<zip name>.smoke-<date>.log`.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from datetime import datetime
from pathlib import Path

REPOSITORY = "user_default"


def _inside_blender(module: str, full: bool, check: str) -> None:
    import importlib
    import json
    import runpy
    import threading
    import time
    import urllib.error
    import urllib.request

    import bpy

    MODULE = module  # noqa: N806 - the name it has everywhere below
    addon = importlib.import_module(MODULE)
    # What Blender does itself on enabling; otherwise it reloads the addon, and the port set
    # below is lost.
    addon.__time__ = os.path.getmtime(addon.__file__)
    addon.__addon_enabled__ = False
    preferences = importlib.import_module(f"{MODULE}.preferences")
    read_config = preferences.read_config
    config_class = importlib.import_module(f"{MODULE}.core.config").BridgeConfig
    config = config_class(host="127.0.0.1", port=0)  # 0: the system gives a free one
    preferences.read_config = lambda: config
    bpy.ops.preferences.addon_enable(module=MODULE)
    assert MODULE in bpy.context.preferences.addons, "addon not enabled"

    def get(path: str, command: dict[str, object] | None = None) -> dict[str, object]:
        """GET (POST with a `command`) from a thread, while this one runs the engine (no timers
        with -b)."""
        deadline = time.monotonic() + 10  # the server opens its port in its own thread
        while not addon.server_status()["active"]:
            assert time.monotonic() < deadline, "server not listening"
            time.sleep(0.01)
        port = addon.server_status()["port"]
        assert port not in (0, config_class().port), "wrong port"
        answer: list[bytes] = []
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=None if command is None else json.dumps(command).encode(),
            headers={"Content-Type": "application/json"},
        )

        def fetch() -> None:
            try:
                with urllib.request.urlopen(request, timeout=10) as reply:
                    answer.append(reply.read())
            except urllib.error.HTTPError as error:  # an error reply has a body too
                answer.append(error.read())

        thread = threading.Thread(target=fetch)
        thread.start()
        while thread.is_alive():
            addon._engine.tick()
            time.sleep(0.01)
        assert answer, f"no answer on {path}"
        result: dict[str, object] = json.loads(answer[0])
        return result

    def run(op: str, **params: object) -> dict[str, object]:
        return get("/command", {"op": op, "params": params})

    assert get("/capabilities"), "empty /capabilities"
    live = get("/paths?paths=mode")
    assert live["result"] == {"values": {"mode": "OBJECT"}}, f"unexpected mode: {live}"

    # Without a window, opening a menu would crash Blender: refused, and Blender still answers.
    for reply in (
        run("menu.call", name="VIEW3D_MT_object"),
        run("operator.run", idname="wm.call_menu_pie", args={"name": "VIEW3D_MT_shading_pie"}),
        run("operator.run", idname="wm.call_panel", args={"name": "VIEW3D_PT_overlay"}),
        run("keymap.run", type="A", shift=True),  # the Add menu
    ):
        assert reply["code"] == 409, f"interface without a window: {reply}"
    added = run("operator.run", idname="mesh.primitive_cube_add")
    assert added["code"] == 200, f"operator without interface refused: {added}"

    prefs = bpy.context.preferences.addons[MODULE].preferences
    prefs.port = 17300
    assert read_config().port == 17300, "preferences not read"
    integration = importlib.import_module(f"{MODULE}.core.integration").load_integration()
    assert (integration is not None) == full, "integration loaded, or not, against the .zip"
    bridge_preferences = preferences.BridgeAddonPreferences
    assert (type(prefs) is not bridge_preferences) == full, "wrong preferences"
    assert isinstance(prefs, bridge_preferences), "preferences without those of the bridge"
    if check:
        runpy.run_path(check, init_globals={"MODULE": MODULE, "addon": addon})

    bpy.ops.preferences.addon_disable(module=MODULE)
    assert addon._transport is None, "server still running"
    bpy.ops.preferences.addon_enable(module=MODULE)
    assert get("/capabilities"), "no answer after disabling and enabling again"
    bpy.ops.preferences.addon_disable(module=MODULE)
    print("SMOKE OK", flush=True)


def _run(cmd: list[str], env: dict[str, str], timeout: float = 120) -> tuple[bool, str]:
    """Run `cmd`: did it succeed, and everything it printed (stdout and stderr, in order)."""
    header = f"$ {' '.join(cmd)}\n"
    # A file, not a pipe: what was printed before a timeout is kept too.
    with tempfile.TemporaryFile() as file:
        try:
            code = subprocess.run(
                cmd, env=env, check=False, stdout=file, stderr=subprocess.STDOUT, timeout=timeout
            ).returncode
            end = f"exit code {code}"
        except subprocess.TimeoutExpired:
            code, end = None, f"stopped after {timeout:.0f} s"
        file.seek(0)
        text = file.read().decode("utf-8", "replace")
    return code == 0, f"{header}{text}\n[{end}]\n"


def main() -> None:
    import argparse

    from build_release import find_blender
    from isolated_blender import isolated_env

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("zip", type=Path)
    parser.add_argument("--blender", type=Path, help="Blender executable (otherwise: search)")
    parser.add_argument("--check", type=Path, help="Python file run inside Blender, add-on enabled")
    args = parser.parse_args()
    if args.check is not None and not args.check.is_file():
        sys.exit(f"file not found: {args.check}")
    found = [str(args.blender)] if args.blender else find_blender()[0]
    if found is None:
        sys.exit("Blender not found: pass --blender <path> or set BLENDER_BIN")
    with zipfile.ZipFile(args.zip) as archive:
        full = "integration/__init__.py" in archive.namelist()
        manifest = tomllib.loads(archive.read("blender_manifest.toml").decode("utf-8"))
    module = f"bl_ext.{REPOSITORY}.{manifest['id']}"
    check = str(args.check.resolve()) if args.check else ""

    with isolated_env() as env:
        ok, output = _run(
            [*found, "--command", "extension", "install-file", "-r", REPOSITORY,
             str(args.zip.resolve())],
            env,
        )
        if ok:
            started, text = _run(
                [*found, "-b", "--python-exit-code", "1", "--python", __file__, "--",
                 module, "full" if full else "alone", check],
                env,
            )
            ok = started and "SMOKE OK" in text and "Traceback" not in text
            output += text
        for report in sorted(Path(env["TMPDIR"]).rglob("*.crash.txt")):
            output += f"\n--- {report.name} ---\n{report.read_text(errors='replace')}"
    if not ok:
        log = args.zip.with_name(f"{args.zip.stem}.smoke-{datetime.now():%Y%m%d-%H%M%S-%f}.log")
        log.write_text(output, encoding="utf-8")
        sys.exit(f"{output}\nsmoke test failed: {args.zip}\nfull output kept in {log}")
    print(f"{args.zip.name}: OK ({manifest['name']})")


if __name__ == "__main__":
    if "bpy" in sys.modules or "--python" in sys.argv:
        _inside_blender(sys.argv[-3], sys.argv[-2] == "full", sys.argv[-1])
    else:
        main()
