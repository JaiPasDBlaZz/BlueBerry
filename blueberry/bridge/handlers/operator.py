# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler operator.run: runs ANY bpy.ops.<family>.<op>.

Thin layer over the shared invocation engine `_ops_run`: validates
the idname, optional mode switch, then delegates to `_ops_run.call_operator`.
Presets (e.g. brush.activate) reuse the same engine with pre-filled
params. Live ops catalog: GET /ops?category=<family> (query.ops).

⚠️ Allows any Blender operation, including destructive ones (e.g. object.delete) —
this bridge is designed for trusted local use; web pages are refused by
the access guard (transport/security.py).
"""

from __future__ import annotations

from typing import Any

from ...bridge.handlers import _ops_run
from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    err,
    ok,
)
from ...core.editors import EDITOR_BY_UI_TYPE, VIEW_3D

# Blender operators that run a Python file given by its path: the same door as `script.run`.
_RUNS_A_FILE = frozenset({"script.python_file_run", "script.execute_preset"})


def run_operator(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Run an arbitrary bpy.ops operator.

    params :
      - idname (required): "<family>.<op>", e.g. "object.shade_smooth", "transform.bend"
      - args={} (optional): kwargs passed as is to the operator
      - execute=False (optional): False = INVOKE_DEFAULT (like a click, modal/popup);
        True = EXEC_DEFAULT (applies the args immediately, headless)
      - mode (optional, mode_set vocab): first switches to this mode (auto_mode)
      - editor (optional, `Area.ui_type`, default VIEW_3D): view to run in, e.g.
        "ShaderNodeTree" for a `node.*` operator (see core/editors.py)
    """
    parts, error = _ops_run.split_idname(params.get("idname"))
    if error is not None:
        return error
    family, op = parts  # type: ignore[misc]
    idname = f"{family}.{op}"
    if idname in _RUNS_A_FILE:
        refused = ctx.refuse_scripts()
        if refused is not None:
            return refused

    args = params.get("args", {})
    if not isinstance(args, dict):
        return err(400, "'args' must be an object")
    execute = bool(params.get("execute", False))

    editor = params.get("editor", VIEW_3D)
    if not isinstance(editor, str) or editor not in EDITOR_BY_UI_TYPE:
        return err(400, f"unknown editor: {editor!r} (see GET /editors)")

    required_mode = params.get("mode")
    if required_mode is not None:
        if not isinstance(required_mode, str):
            return err(400, "mode must be a str (mode_set vocab)")
        mode_err = ctx.ensure_mode(required_mode, ctx.resolve_auto(params))
        if mode_err is not None:
            return mode_err

    func, error = _ops_run.resolve_operator(family, op)
    if error is not None:
        return error

    res, error = _ops_run.call_operator(
        func,
        idname=idname,
        args=args,
        exec_ctx="EXEC_DEFAULT" if execute else "INVOKE_DEFAULT",
        editor=editor,
    )
    if error is not None:
        return error

    import bpy

    return ok(
        {
            "idname": idname,
            "result": "RUNNING_MODAL" if "RUNNING_MODAL" in res else "FINISHED",
            "mode": getattr(bpy.context, "mode", None),
        }
    )


HANDLERS = {"operator.run": run_operator}
