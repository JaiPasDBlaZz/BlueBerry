# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared base for RUNNING bpy.ops operators (the “run”).

Invocation engine reused by all command handlers: `operator.run`
exposes it as is (free idname/args), and the presets (e.g. `brush.activate`)
call it with pre-filled params. Three steps:

- `split_idname`: validates the `<family>.<op>` format WITHOUT touching bpy (headless OK);
- `resolve_operator`: resolves `bpy.ops.<family>.<op>`;
- `call_operator`: calls the operator under a VIEW_3D override and checks the result.

THREAD: main. Imports bpy lazily.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ...bridge.handlers._shared import (
    CommandResult,
    enum_flags_to_sets,
    err,
    find_area_override,
)
from ...core.editors import EDITOR_BY_UI_TYPE, VIEW_3D

OperatorFunc = Callable[..., set[str]]

# Operator return statuses considered a success (see WindowManager
# operator return items in Blender):
#   FINISHED      — the operator ran and applied;
#   RUNNING_MODAL — modal operator started (will hand back control later);
#   INTERFACE     — the operator delegated to the UI (popup/menu/file browser),
#                   e.g. wm.call_menu with INVOKE_DEFAULT returns {'INTERFACE'};
#   PASS_THROUGH  — the event is passed through (the op does not object).
# None of them blocks Blender or leaves the UI in an error state; only
# CANCELLED (and an empty set) are still classified as failures.
_OK_OPERATOR_STATUS = frozenset(
    {"FINISHED", "RUNNING_MODAL", "INTERFACE", "PASS_THROUGH"}
)


# Operators that only open a piece of interface (menu, pie, popover, search, text field).
# Without a window, several of them crash Blender (5.3.1). The others, dialogs included, stay
# allowed: with `-b`, Blender runs INVOKE_DEFAULT like EXEC_DEFAULT, so nothing opens.
_INTERFACE_OPERATORS = frozenset(
    {
        "object.add_modifier_menu",
        "scene.add_compositor_effect_menu",
        "sequencer.add_strip_modifier_menu",
        "ui.region_start_filter",
        "view3d.object_mode_pie_or_toggle",
        "wm.call_asset_shelf_popover",
        "wm.call_menu",
        "wm.call_menu_pie",
        "wm.call_panel",
        "wm.context_menu_enum",
        "wm.context_pie_enum",
        "wm.operator_pie_enum",
        "wm.search_menu",
        "wm.search_operator",
        "wm.search_single_menu",
        "wm.splash",
        "wm.splash_about",
        "wm.toolbar",
        "wm.toolbar_fallback_pie",
        "wm.toolbar_prompt",
    }
)


def _has_window() -> bool:
    """Can Blender show something? THREAD: main."""
    import bpy

    # With `-b`, `windows` still lists the window of the startup file: it is never drawn.
    if bpy.app.background:
        return False
    wm = bpy.context.window_manager
    return wm is not None and len(wm.windows) > 0


def split_idname(
    idname: Any,
) -> tuple[tuple[str, str] | None, CommandResult | None]:
    """Validate the `<family>.<op>` format (pure, no bpy → testable headless).

    Returns ((family, op), None) if OK, otherwise (None, err 400).
    """
    if not idname or not isinstance(idname, str):
        return None, err(400, "required param: idname (str)")
    parts = idname.split(".")
    if len(parts) != 2 or not all(parts):
        return None, err(400, f"invalid idname: {idname!r} (expected '<family>.<op>')")
    return (parts[0], parts[1]), None


def resolve_operator(
    family: str, op: str
) -> tuple[OperatorFunc | None, CommandResult | None]:
    """Resolve `bpy.ops.<family>.<op>`. Returns (func, None) or (None, err 400)."""
    import bpy

    try:
        # bpy.ops returns a callable for any name: only its RNA type tells if it exists.
        func = getattr(getattr(bpy.ops, family), op)
        func.get_rna_type()
    except (AttributeError, KeyError):
        return None, err(400, f"operator not found in bpy.ops: {family}.{op}")
    return func, None


def _bpy_args(func: OperatorFunc, args: dict[str, Any]) -> dict[str, Any]:
    """JSON arguments -> bpy ones (multi-value enums: list -> set)."""
    get_rna_type = getattr(func, "get_rna_type", None)
    if not args or get_rna_type is None:
        return args
    properties = get_rna_type().properties
    return {k: enum_flags_to_sets(v, properties.get(k)) for k, v in args.items()}


def call_operator(
    func: OperatorFunc,
    *,
    idname: str = "",
    args: dict[str, Any] | None = None,
    exec_ctx: str | None = "INVOKE_DEFAULT",
    editor: str = VIEW_3D,
) -> tuple[set[str] | None, CommandResult | None]:
    """Call a resolved operator under an override of the `editor` view (VIEW_3D by default).

    exec_ctx : "INVOKE_DEFAULT" (click/modal/popup), "EXEC_DEFAULT" (headless,
               applies the args immediately), or None (Blender's default context,
               without forcing it — useful for ops like asset_activate).
    editor   : `Area.ui_type` of the view to run in (e.g. "ShaderNodeTree"): a
               Shader Editor shortcut must run IN a Shader Editor. 409 if
               no area of this view is open (except VIEW_3D: historical fallback
               to the current context).
    409 too for an operator that opens a menu or a popup when Blender has no window (`-b`).
    Returns (result_set, None) on success (see _OK_OPERATOR_STATUS), otherwise (None, err).
    """
    import bpy

    label = idname or "operator"
    if idname in _INTERFACE_OPERATORS and not _has_window():
        return None, err(409, f"no Blender window to open the interface of {label}")

    call_args = _bpy_args(func, args or {})

    def _call() -> set[str]:
        if exec_ctx is None:
            return func(**call_args)
        return func(exec_ctx, **call_args)

    override = find_area_override(editor)
    if override is None and editor != VIEW_3D:
        name = EDITOR_BY_UI_TYPE[editor].label if editor in EDITOR_BY_UI_TYPE else editor
        return None, err(409, f"no “{name}” area open in Blender for {label}")
    try:
        if override is not None:
            with bpy.context.temp_override(**override):
                res = _call()
        else:
            res = _call()
    except TypeError as e:  # unknown argument, value of the wrong type or outside an enum
        return None, err(400, f"{label}: arguments refused: {e}")
    except RuntimeError as e:
        return None, err(500, f"{label} failed: {e}")

    # An operator can succeed without FINISHED: modal (RUNNING_MODAL), delegation
    # to the UI (INTERFACE, e.g. wm.call_menu/popup) or pass-through (PASS_THROUGH).
    if not (_OK_OPERATOR_STATUS & set(res)):
        return None, err(500, f"{label} did not complete: {res}")
    return set(res), None
