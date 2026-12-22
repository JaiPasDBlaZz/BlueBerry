# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler script.run: runs a Python file (.py) like the Text Editor's “Run Script”.

The client sends a path, never source code: the bridge only runs files that are already
on this computer (like `bpy.ops.script.python_file_run`, reachable through
`operator.run`), and the key always runs the version saved on disk.

THREAD: main. The compile/run/capture part (`execute_file`) does not touch bpy.
"""

from __future__ import annotations

import io
import os
import sys
import tokenize
import traceback
from contextlib import redirect_stderr, redirect_stdout
from typing import Any, TextIO

from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    err,
    ok,
)
from ...bridge.modes import MODE_SET_TO_CONTEXT
from ...context.areas import find_area_override
from ...core.editors import EDITOR_BY_UI_TYPE, VIEW_3D
from ...core.logging import get_logger

log = get_logger(__name__)

# The result goes through a WebSocket message (1 MiB at most) to a small panel.
MAX_OUTPUT = 20_000


class _Tee(io.TextIOBase):
    """Keeps what the script prints, and still shows it in the Blender console."""

    def __init__(self, console: TextIO | None, kept: io.StringIO) -> None:
        self._console = console
        self._kept = kept

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        room = MAX_OUTPUT - self._kept.tell()
        if room > 0:
            self._kept.write(text[:room])
        if self._console is not None:
            self._console.write(text)
        return len(text)

    def flush(self) -> None:
        if self._console is not None:
            self._console.flush()


def check_path(path: object) -> CommandResult | None:
    """None if `path` designates a readable Python file, otherwise an err 400."""
    if not path or not isinstance(path, str):
        return err(400, "required param: path (absolute path of a .py file)")
    if not os.path.isabs(path):
        return err(400, f"the path must be absolute: {path!r}")
    if not path.lower().endswith(".py"):
        return err(400, f"not a Python file (.py): {path!r}")
    if not os.path.isfile(path):
        return err(400, f"script not found: {path}")
    return None


def execute_file(path: str) -> CommandResult:
    """Compile and run `path` as `__main__`. Never raises.

    `result` (also present on failure): `output` (stdout + stderr), and on failure
    `line` (in this file, if known) and `traceback`.
    """
    try:
        with tokenize.open(path) as file:  # honors the `coding:` line and the BOM
            code = compile(file.read(), path, "exec")
    except (SyntaxError, ValueError) as e:  # ValueError: undecodable text, null bytes
        line = getattr(e, "lineno", None)
        return _failure(400, e, line, "", "".join(traceback.format_exception_only(e)))
    except OSError as e:
        return err(400, f"script unreadable: {e}")

    kept = io.StringIO()
    namespace = {"__name__": "__main__", "__file__": path}
    try:
        with redirect_stdout(_Tee(sys.stdout, kept)), redirect_stderr(_Tee(sys.stderr, kept)):
            exec(code, namespace)  # noqa: S102 - the purpose of this op
    except SystemExit as e:  # `sys.exit()` ends the script, not Blender
        if e.code not in (None, 0):
            return _failure(500, e, _line_in(path, e), kept.getvalue(), "")
    except Exception as e:  # noqa: BLE001 - any script error goes back to the client
        # Frames of the script only, not those of the bridge.
        frames = e.__traceback__.tb_next if e.__traceback__ is not None else None
        text = "".join(traceback.format_exception(type(e), e, frames))
        print(text, file=sys.stderr)
        return _failure(500, e, _line_in(path, e), kept.getvalue(), text)
    return ok({"path": path, "output": kept.getvalue()})


def _line_in(path: str, error: BaseException) -> int | None:
    """Last line of `path` reached by the error (the deepest one may be in a library)."""
    lines = [f.lineno for f in traceback.extract_tb(error.__traceback__) if f.filename == path]
    return lines[-1] if lines else None


def _failure(
    code: int, error: BaseException, line: int | None, output: str, trace: str
) -> CommandResult:
    reason = error.msg if isinstance(error, SyntaxError) else str(error)
    message = f"{type(error).__name__}: {reason}" if reason else type(error).__name__
    if line is not None:
        message += f" (line {line})"
    failure = err(code, message)
    failure["result"] = {"line": line, "traceback": trace[-MAX_OUTPUT:], "output": output}
    return failure


def check_target(params: dict[str, Any]) -> CommandResult | None:
    """None if `mode` and `editor` say where to run, otherwise an err 400. No bpy."""
    mode, editor = params.get("mode"), params.get("editor")
    if mode and editor:
        return err(400, "choose a mode or an editor, not both")
    if mode and (not isinstance(mode, str) or mode not in MODE_SET_TO_CONTEXT):
        return err(400, f"unknown mode: {mode!r}")
    if editor and (not isinstance(editor, str) or editor not in EDITOR_BY_UI_TYPE):
        return err(400, f"unknown editor: {editor!r}")
    return None


def _target_override(
    params: dict[str, Any], ctx: HandlerContext
) -> tuple[dict[str, Any] | None, CommandResult | None]:
    """Where the script runs: (context override, None), or (None, why it cannot run there)."""
    mode, editor = params.get("mode"), params.get("editor")
    if mode:
        refused = ctx.ensure_mode(mode, auto=True)
        if refused is not None:
            refused["error"] = f"cannot run in {mode} mode: {refused['error']}"
            return None, refused
        return find_area_override(VIEW_3D), None
    if editor:
        override = find_area_override(editor)
        if override is None:
            label = EDITOR_BY_UI_TYPE[editor].label
            return None, err(
                409, f"no {label} open in Blender: open one, or set the key to Auto"
            )
        return override, None
    return find_area_override(), None


def run_script(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Run a Python file as a single undo step, where the user works or where the key says.

    Refused (403) until the user allows scripts in the preferences of the add-on.

    params : path (required), absolute path of a .py file on this computer;
    mode (optional, mode_set vocabulary): switch to this mode first, run in a 3D View;
    editor (optional, `Area.ui_type`): run in an open editor of this kind.
    Neither (Auto): the editor under the mouse, failing that a 3D View.
    """
    path = params.get("path")
    error = ctx.refuse_scripts() or check_path(path) or check_target(params)
    if error is not None:
        return error
    assert isinstance(path, str)

    import bpy

    override, refused = _target_override(params, ctx)
    if refused is not None:
        return refused
    if override is not None:
        with bpy.context.temp_override(**override):
            result = execute_file(path)
    else:
        result = execute_file(path)
    # A script that failed halfway may have changed the scene: undoable too.
    try:
        bpy.ops.ed.undo_push(message=f"Run {os.path.basename(path)}")
    except RuntimeError as e:  # no undo here (background mode…)
        log.debug("undo step not recorded: %s", e)
    return result


HANDLERS = {"script.run": run_script}
