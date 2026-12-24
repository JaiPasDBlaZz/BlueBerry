# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Blenders launched by the tools never share the user's folders (tools/isolated_blender.py)."""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import signal
import subprocess
import sys
import time
from types import ModuleType

import pytest

_SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "tools" / "isolated_blender.py"
_TEMPORARY = ("TMPDIR", "TEMP", "TMP")


@pytest.fixture
def isolated() -> ModuleType:
    spec = importlib.util.spec_from_file_location("isolated_blender", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_own_folders_deleted_afterwards(
    isolated: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BLENDER_USER_CONFIG", "/home/me/.config/blender")
    with isolated.isolated_env() as first, isolated.isolated_env() as second:
        assert "BLENDER_USER_CONFIG" not in first, "would win over BLENDER_USER_RESOURCES"
        temporary = {first[name] for name in _TEMPORARY}
        assert len(temporary) == 1 and temporary != {os.environ.get("TMPDIR")}
        folders = [pathlib.Path(env[name]) for env in (first, second)
                   for name in ("TMPDIR", "BLENDER_USER_RESOURCES")]
        assert len(set(folders)) == 4 and all(f.is_dir() for f in folders)
        (folders[0] / "quit.blend").touch()
    assert not any(f.exists() for f in folders)
    assert os.environ["BLENDER_USER_CONFIG"] == "/home/me/.config/blender"


def test_launch_gives_the_environment_and_the_exit_code(
    isolated: ModuleType, tmp_path: pathlib.Path
) -> None:
    out = tmp_path / "env.json"
    code = "import json, os, sys; json.dump(dict(os.environ), open(sys.argv[1], 'w')); sys.exit(7)"
    assert isolated.launch([sys.executable, "-c", code, str(out)]) == 7
    temporary = pathlib.Path(json.loads(out.read_text())["TMPDIR"])
    assert temporary.parent.name.startswith("bcb-blender-") and not temporary.parent.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="no SIGTERM on Windows")
def test_stopping_the_script_stops_blender_and_cleans(tmp_path: pathlib.Path) -> None:
    out = tmp_path / "started"
    code = (
        "import os, sys, time; p = sys.argv[1]; "
        "open(p + '.part', 'w').write(os.environ['TMPDIR']); os.rename(p + '.part', p); "
        "time.sleep(60)"
    )
    script = subprocess.Popen(
        [sys.executable, str(_SCRIPT), "--blender", sys.executable, "-c", code, str(out)]
    )
    deadline = time.monotonic() + 10
    while not out.exists():
        assert time.monotonic() < deadline, "not started"
        time.sleep(0.02)
    script.send_signal(signal.SIGTERM)
    assert script.wait(timeout=10) != 0
    assert not pathlib.Path(out.read_text()).parent.exists()
