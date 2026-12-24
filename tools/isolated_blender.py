# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Launch a Blender that cannot touch your own session: to test by hand or from a script.

    python tools/isolated_blender.py [--blender <path>] [any Blender argument…]

When a Blender with a window quits, it replaces `quit.blend` in the temporary folder: that is what
“Recover Last Session” opens. Auto-saves go there too. This one gets a temporary folder and a user
folder (preferences, extensions, startup file) of its own, deleted once it has quit.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path

# Each one would take precedence over BLENDER_USER_RESOURCES.
_USER_FOLDERS = (
    "BLENDER_USER_CONFIG", "BLENDER_USER_SCRIPTS", "BLENDER_USER_EXTENSIONS",
    "BLENDER_USER_DATAFILES",
)


@contextlib.contextmanager
def isolated_env() -> Iterator[dict[str, str]]:
    """Environment for a Blender with its own temporary and user folders, deleted at the end.

    Blender writes its crash reports in the temporary one (`TMPDIR`).
    """
    # Windows may still hold a file for a moment after Blender has quit.
    with tempfile.TemporaryDirectory(prefix="bcb-blender-", ignore_cleanup_errors=True) as folder:
        user, temporary = Path(folder) / "user", Path(folder) / "tmp"
        user.mkdir()
        temporary.mkdir()
        env = {k: v for k, v in os.environ.items() if k not in _USER_FOLDERS}
        env["BLENDER_USER_RESOURCES"] = str(user)
        # TMPDIR on Linux and macOS, TEMP and TMP on Windows.
        env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(temporary)))
        yield env


def launch(command: Sequence[str]) -> int:
    """Run an isolated Blender until it quits; returns its exit code."""
    with isolated_env() as env:
        process = subprocess.Popen(command, env=env)
        # Stopping this script stops Blender, then the folders are deleted.
        previous = signal.signal(signal.SIGTERM, lambda *_: process.terminate())
        try:
            while True:
                try:
                    return process.wait()
                except KeyboardInterrupt:  # Blender received Ctrl+C too: let it finish
                    continue
        finally:
            signal.signal(signal.SIGTERM, previous)


def run_script(script: str) -> int:
    """Run one of our scripts in an isolated Blender, without a window."""
    return launch([*_blender(), "-b", "--factory-startup", "--python", script])


def _blender() -> list[str]:
    from build_release import find_blender

    found = find_blender()[0]
    if found is None:
        sys.exit("Blender not found: set BLENDER_BIN")
    return found


def main() -> None:
    args = sys.argv[1:]
    if args[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return
    if args[:1] == ["--blender"] and len(args) > 1:
        sys.exit(launch(args[1:]))
    sys.exit(launch([*_blender(), *args]))


if __name__ == "__main__":
    main()
