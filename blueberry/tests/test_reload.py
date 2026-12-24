# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reloading the addon without restarting Blender: no stale submodule.

Blender re-executes `__init__.py` (`importlib.reload`) when the extension is updated
while it was disabled, or on “Reload Scripts” (F3), without clearing `sys.modules`.
Without a purge, the old submodule code stayed active until restart.

Replayed outside Blender in a separate process: the reload purges `sys.modules`,
it must not touch the pytest session's modules.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import textwrap

_PACKAGE = pathlib.Path(__file__).resolve().parents[1]

_SCRIPT = textwrap.dedent(
    """
    import importlib, pathlib, sys
    import blueberry as pkg
    from blueberry import context
    from blueberry.context import keymap_reader
    from blueberry.core import keys
    from blueberry.transport import server

    # On-disk update of a submodule, then re-execution of the package.
    keys_py = pathlib.Path(keys.__file__)
    keys_py.write_text(keys_py.read_text() + "\\nMARKER = 'new'\\n")
    importlib.reload(pkg)

    from blueberry import context as context_after  # via the attribute
    from blueberry.context import keymap_reader as keymap_reader_after
    from blueberry.core import keys as keys_after

    assert context_after is not context, "stale submodule attribute"
    assert keymap_reader_after is not keymap_reader, "stale submodule"
    assert getattr(keys_after, "MARKER", None) == "new", "change not reloaded"
    server_after = sys.modules["blueberry.transport.server"]
    assert server_after is not server, "stale top-level import"
    assert pkg.WebSocketTransport is server_after.WebSocketTransport
    print("OK")
    """
)


def test_reload_reimports_every_submodule(tmp_path: pathlib.Path) -> None:
    shutil.copytree(
        _PACKAGE,
        tmp_path / "blueberry",
        ignore=shutil.ignore_patterns("__pycache__", "tests"),
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", _SCRIPT],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "OK"


def test_first_import_keeps_already_loaded_modules() -> None:
    """On first import (nominal case), the purge touches nothing else."""
    import blueberry

    assert sys.modules["blueberry"] is blueberry
    assert "blueberry.transport.server" in sys.modules
