# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler mode.set: changes the Blender mode via object.mode_set."""

from __future__ import annotations

from typing import Any

from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    err,
    ok,
)
from ...bridge.modes import MODE_SET_TO_CONTEXT


def set_mode(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Change the Blender mode via object.mode_set.

    params : mode (required, mode_set vocab); toggle=False (optional).
    """
    mode = params.get("mode")
    if not mode:
        return err(400, "required param: mode")
    if not isinstance(mode, str) or mode not in MODE_SET_TO_CONTEXT:
        return err(400, f"unknown mode: {mode!r}")
    toggle = bool(params.get("toggle", False))
    mode_err = ctx.do_mode_set(mode, toggle)
    if mode_err is not None:
        return mode_err
    import bpy

    return ok({"mode": getattr(bpy.context, "mode", None)})


HANDLERS = {"mode.set": set_mode}
