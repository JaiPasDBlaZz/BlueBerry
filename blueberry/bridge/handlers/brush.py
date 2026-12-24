# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler brush.activate: `_ops_run` preset for bpy.ops.brush.asset_activate.

Preset of the shared invocation engine: validates the asset reference + mode
compatibility, then delegates the call to `_ops_run.call_operator` with
pre-filled params (idname brush.asset_activate). Re-reads the active brush afterwards.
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
from ...core.modes import (
    MODE_SET_TO_CONTEXT,
    PAINT_ATTR_BY_MODE,
)


def activate(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Activate a brush via bpy.ops.brush.asset_activate.

    params : asset_library_type, relative_asset_identifier, mode (required);
             asset_library_identifier="" and use_toggle=False (optional).
    """
    lib_type = params.get("asset_library_type")
    rel = params.get("relative_asset_identifier")
    mode = params.get("mode")
    if not lib_type or not rel or not mode:
        return err(
            400,
            "required params: asset_library_type, relative_asset_identifier, mode",
        )

    lib_id = params.get("asset_library_identifier", "")
    if not all(isinstance(value, str) for value in (lib_type, rel, mode, lib_id)):
        return err(400, "the asset reference and the mode must be strings")

    if mode not in PAINT_ATTR_BY_MODE:
        return err(
            400,
            f"unknown brush mode: {mode!r} "
            f"(expected: {', '.join(sorted(PAINT_ATTR_BY_MODE))})",
        )
    accepted = MODE_SET_TO_CONTEXT[mode]

    import bpy

    current = getattr(bpy.context, "mode", None)
    if current not in accepted:
        return err(
            409,
            f"current mode {current!r} incompatible with a {mode} brush "
            f"(switch Blender to the right mode before activating this brush)",
        )

    # Blender 5.0 crashes when it activates a Grease Pencil brush without a window (`-b`).
    if "GREASE_PENCIL" in mode and not _ops_run._has_window():
        return err(409, "no Blender window to activate a Grease Pencil brush")

    func, error = _ops_run.resolve_operator("brush", "asset_activate")
    if error is not None:
        return error

    kwargs = {
        "asset_library_type": lib_type,
        "asset_library_identifier": lib_id,
        "relative_asset_identifier": rel,
        "use_toggle": bool(params.get("use_toggle", False)),
    }
    _res, error = _ops_run.call_operator(
        func, idname="brush.asset_activate", args=kwargs, exec_ctx=None
    )
    if error is not None:
        return error
    return ok({"active_brush": _active_brush_name(mode)})


def _active_brush_name(mode: str) -> str | None:
    """Re-read the name of the mode's active brush after activation."""
    import bpy

    try:
        ts = getattr(bpy.context, "tool_settings", None)
        paint = getattr(ts, PAINT_ATTR_BY_MODE.get(mode, ""), None)
        brush = getattr(paint, "brush", None)
        return brush.name if brush is not None else None
    except Exception:  # noqa: BLE001
        return None


HANDLERS = {"brush.activate": activate}
