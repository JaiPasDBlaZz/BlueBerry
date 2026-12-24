# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bridge in a Blender without UI, to test a client (web, native program…).

    python tools/serve_blender.py                  # port 17190
    BCB_PORT=17200 python tools/serve_blender.py

Runs itself in an isolated Blender (see isolated_blender.py; BLENDER_BIN to choose it).

Enables the addon from this repository (not the installed version) on a dedicated port, so as
not to disturb a Blender already open on 17112, then runs the engine loop by
hand (with `-b`, Blender does not run timers). Factory scene: a Cube, a camera,
a light. Ctrl+C to stop.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

if "--python" not in sys.argv:  # not in Blender yet
    from isolated_blender import run_script

    sys.exit(run_script(__file__))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blueberry as addon  # noqa: E402


def main() -> None:
    from blueberry import preferences
    from blueberry.core.config import BridgeConfig

    # Blender replaces the Ctrl+C handler: we put Python's back.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    port = int(os.environ.get("BCB_PORT", "17190"))
    preferences.read_config = lambda: BridgeConfig(
        host="127.0.0.1",
        port=port,
        # This test bridge accepts the test web client (Client-web-v2, `npm run dev`).
        allowed_origins=("http://localhost:5173", "http://127.0.0.1:5173"),
    )
    addon.register()
    engine = addon._engine
    assert engine is not None
    print(f"bridge ready: ws://127.0.0.1:{port} (Ctrl+C to stop)", flush=True)
    try:
        while True:
            time.sleep(engine.tick())
    except KeyboardInterrupt:
        pass
    finally:
        addon.unregister()


main()
