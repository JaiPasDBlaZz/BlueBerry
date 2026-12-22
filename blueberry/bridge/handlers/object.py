# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler object.set_active: targets an object (makes it active and selects it)."""

from __future__ import annotations

from typing import Any

from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    err,
    ok,
)


def set_active(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Target an object: make it active and select it (by name).

    params : name (required). Looked up in the current view layer.
    """
    name = params.get("name")
    if not name or not isinstance(name, str):
        return err(400, "required param: name (str)")

    import bpy

    view_layer = getattr(bpy.context, "view_layer", None)
    objs = getattr(view_layer, "objects", None) if view_layer is not None else None
    obj = objs.get(name) if objs is not None else None
    if obj is None:
        return err(400, f"object not found in the view layer: {name!r}")
    # Leaving another object in Edit or Sculpt mode behind would strand it there: like a
    # click in Blender, the current object goes back to Object mode first.
    active = view_layer.objects.active
    if active is not None and active != obj and getattr(bpy.context, "mode", "OBJECT") != "OBJECT":
        mode_err = ctx.do_mode_set("OBJECT")
        if mode_err is not None:
            return mode_err
    try:
        obj.select_set(True)
        view_layer.objects.active = obj
    except Exception as e:  # noqa: BLE001
        return err(500, f"cannot make {name!r} active: {e}")
    return ok({"active_object": obj.name})


HANDLERS = {"object.set_active": set_active}
