# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""script.run: validation, output, errors (without Blender)."""

from __future__ import annotations

from pathlib import Path

import pytest

from blueberry.bridge.handlers import script


def _write(tmp_path: Path, source: str | bytes) -> str:
    path = tmp_path / "my script.py"
    path.write_bytes(source if isinstance(source, bytes) else source.encode())
    return str(path)


@pytest.mark.parametrize("path", [None, "", 3, "relative.py", "/etc/passwd", "/nowhere/x.py"])
def test_bad_paths(path: object) -> None:
    result = script.check_path(path)
    assert result is not None and result["code"] == 400


def test_runs_as_main_and_keeps_the_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, "if __name__ == '__main__':\n    print('é', __file__)\n")
    assert script.check_path(path) is None
    result = script.execute_file(path)
    assert result["status"] == "ok"
    assert result["result"]["output"] == f"é {path}\n"
    assert "é" in capsys.readouterr().out, "still printed in the console"


def test_functions_see_their_globals(tmp_path: Path) -> None:
    path = _write(tmp_path, "import math\ndef f():\n    return math.pi\nprint(round(f()))\n")
    assert script.execute_file(path)["result"]["output"] == "3\n"


def test_error_gives_the_line_and_only_the_script_frames(tmp_path: Path) -> None:
    path = _write(tmp_path, "print('before')\n\nint('x')\n")
    result = script.execute_file(path)
    assert result["code"] == 500
    assert result["error"].startswith("ValueError:") and result["error"].endswith("(line 3)")
    assert result["result"]["line"] == 3
    assert result["result"]["output"].startswith("before\n")
    assert str(Path("handlers/script.py")) not in result["result"]["traceback"]


def test_syntax_error_runs_nothing(tmp_path: Path) -> None:
    path = _write(tmp_path, "print('never')\nfor\n")
    result = script.execute_file(path)
    assert (result["code"], result["result"]["line"]) == (400, 2)
    assert result["result"]["output"] == ""


def test_undecodable_file(tmp_path: Path) -> None:
    assert script.execute_file(_write(tmp_path, b"# \xff\xfe\n"))["code"] == 400


@pytest.mark.parametrize(("arg", "status"), [("", "ok"), ("0", "ok"), ("1", "error")])
def test_sys_exit_does_not_leave_blender(tmp_path: Path, arg: str, status: str) -> None:
    path = _write(tmp_path, f"import sys\nsys.exit({arg})\n")
    assert script.execute_file(path)["status"] == status


def test_long_output_is_cut(tmp_path: Path) -> None:
    path = _write(tmp_path, "for _ in range(3000):\n    print('0123456789')\n")
    assert len(script.execute_file(path)["result"]["output"]) == script.MAX_OUTPUT


@pytest.mark.parametrize(
    "params",
    [{}, {"mode": "", "editor": ""}, {"mode": "SCULPT"}, {"editor": "ShaderNodeTree"}],
)
def test_targets(params: dict[str, object]) -> None:
    assert script.check_target(params) is None


@pytest.mark.parametrize(
    "params",
    [
        {"mode": "EDIT_MESH"},
        {"editor": "NODE_EDITOR"},
        {"mode": 3},
        {"mode": "EDIT", "editor": "UV"},
    ],
)
def test_bad_targets(params: dict[str, object]) -> None:
    result = script.check_target(params)
    assert result is not None and result["code"] == 400
