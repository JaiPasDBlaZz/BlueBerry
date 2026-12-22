# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler keymap.run: plays a context's shortcut from the network.

Keymap-driven `_ops_run` preset: instead of naming an operator, the client
sends a KEY COMBINATION (ISO `bpy.types.KeyMapItem` fields: type, value,
ctrl, shift, alt, oskey, key_modifier). The bridge resolves it in the current mode's
keymaps and runs the bound operator WITH the properties the keymap attaches to it — so
`F` in Grease Pencil does run `wm.radial_control` on
`tool_settings.gpencil_paint.brush.size`, without the client knowing anything.

Accepted limitation: we reproduce the PER-MODE priority (see keymap_reader.find_item), not
all of Blender's event dispatch (active tool, region under the mouse, running
modal). Mouse shortcuts are listed by `query.keymap` but make no sense here.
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
from ...context import keymap_reader
from ...core.modes import keymap_names_for_context_mode

# Boolean modifier params (ISO KeyMapItem names), all False by default.
_MODIFIERS = ("ctrl", "shift", "alt", "oskey")


def run_keymap(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Resolve a shortcut in the current context and run the bound operator.

    params : type (required, e.g. "F"), value ("PRESS"), ctrl/shift/alt/oskey (False),
             key_modifier ("NONE"), include_generic (True),
             mode + auto_mode (switch BEFORE resolution), execute (False → INVOKE_DEFAULT).
    result : { shortcut, keymap, idname, args, result, mode }.
    """
    event_type = params.get("type")
    if not event_type or not isinstance(event_type, str):
        return err(400, "required param: type (str, e.g. \"F\" — see query.keymap)")

    value = params.get("value", "PRESS")
    key_modifier = params.get("key_modifier", "NONE")
    if not isinstance(value, str) or not isinstance(key_modifier, str):
        return err(400, "value and key_modifier must be str")

    modifiers: dict[str, bool] = {}
    for name in _MODIFIERS:
        flag = params.get(name, False)
        if not isinstance(flag, bool):
            return err(400, f"{name} must be a boolean")
        modifiers[name] = flag

    include_generic = params.get("include_generic", True)
    if not isinstance(include_generic, bool):
        return err(400, "include_generic must be a boolean")

    required_mode = params.get("mode")
    if required_mode is not None and not isinstance(required_mode, str):
        return err(400, "mode must be a str (mode_set vocab)")

    import bpy  # noqa: F401 - beyond this point, we touch Blender

    # The switch must come before resolution: keymaps depend on the current mode.
    if required_mode is not None:
        mode_err = ctx.ensure_mode(required_mode, ctx.resolve_auto(params))
        if mode_err is not None:
            return mode_err

    context_mode = getattr(bpy.context, "mode", "") or ""
    names = keymap_names_for_context_mode(context_mode, include_generic)
    found = keymap_reader.find_item(
        bpy.context,
        names,
        type=event_type,
        value=value,
        key_modifier=key_modifier,
        **modifiers,
    )
    if found is None:
        label = keymap_reader.format_shortcut(_Combo(event_type, modifiers))
        return err(
            409,
            f"no {label!r} shortcut in the current context ({context_mode}) — "
            f"keymaps checked: {', '.join(names)}",
        )
    keymap_name, item = found

    idname = str(getattr(item, "idname", "") or "")
    parts, error = _ops_run.split_idname(idname)
    if error is not None or parts is None:
        return err(409, f"shortcut bound to an unusable idname: {idname!r}")
    func, error = _ops_run.resolve_operator(*parts)
    if error is not None or func is None:
        return error or err(400, f"operator not found: {idname}")

    args = keymap_reader.read_properties(item)
    exec_ctx = "EXEC_DEFAULT" if params.get("execute") else "INVOKE_DEFAULT"
    res, error = _ops_run.call_operator(
        func, idname=idname, args=args, exec_ctx=exec_ctx
    )
    if error is not None:
        return error
    return ok(
        {
            "shortcut": keymap_reader.format_shortcut(item),
            "keymap": keymap_name,
            "idname": idname,
            "args": args,
            "result": sorted(res or ()),
            "mode": getattr(bpy.context, "mode", None),
        }
    )


class _Combo:
    """Carries the fields read by `format_shortcut` to label a missing shortcut."""

    def __init__(self, event_type: str, modifiers: dict[str, bool]) -> None:
        self.type = event_type
        for name, flag in modifiers.items():
            setattr(self, name, flag)


HANDLERS = {"keymap.run": run_keymap}
