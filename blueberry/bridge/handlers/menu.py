# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler menu.call: `_ops_run` preset for bpy.ops.wm.call_menu.

Opens a registered Blender menu by its bl_idname (catalog: query.menus).
Preset of the invocation engine: delegates to `_ops_run.call_operator` (INVOKE, popup).
It is the “run” counterpart of query.menus.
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


def call_menu(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Open a menu by its bl_idname via wm.call_menu.

    params : name (required) — bl_idname of the menu (e.g. "VIEW3D_MT_object"). See query.menus.
    """
    name = params.get("name")
    if not name or not isinstance(name, str):
        return err(400, "required param: name (bl_idname of the menu)")

    func, error = _ops_run.resolve_operator("wm", "call_menu")
    if error is not None:
        return error
    _res, error = _ops_run.call_operator(
        func, idname="wm.call_menu", args={"name": name}, exec_ctx="INVOKE_DEFAULT"
    )
    if error is not None:
        return error
    return ok({"menu": name})


HANDLERS = {"menu.call": call_menu}
