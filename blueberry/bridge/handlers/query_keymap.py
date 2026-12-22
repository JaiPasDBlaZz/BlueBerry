# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler query.keymap: catalog of the shortcuts active in the current context.

WHY: shortcuts are Blender's real interface — that is where a mode's
key → operator + properties pairs live (F for brush size,
U for the Material menu in Grease Pencil…). The bridge exposes them as Blender has them
(`keyconfigs.active` = defaults + user customizations), so that the
client has NO hard-coded shortcut table.

Each item carries a `command` block that can be sent straight back to POST /command —
same contract as `query.radial_controls`. The “run” counterpart is `keymap.run`.
"""

from __future__ import annotations

from typing import Any

from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    err,
    ok,
)
from ...context import keymap_reader
from ...core.editors import EDITOR_BY_UI_TYPE, VIEW_3D, editors_schema, keymap_names_for_editor
from ...core.modes import (
    CONTEXT_TO_MODE_SET,
    keymap_names_for_context_mode,
)


def query_keymap(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Active keymaps for a bpy.context.mode OR a view, items ready to replay.

    params : mode (optional str, bpy.context.mode value; default = current mode),
             editor (optional str, `Area.ui_type`, see GET /editors): ONLY the
               shortcuts specific to this view (3D View: those of `mode` + the view);
               global shortcuts (Screen, Window) are only included with include_generic,
             include_generic (bool, default True without editor, False with editor),
             keymaps (optional list[str]: explicit names, bypasses the table).
    result : { mode, editor, keymaps: [{name, space_type, region_type, keymap_items:[…]}] }.
    """
    mode = params.get("mode")
    if mode is not None and not isinstance(mode, str):
        return err(400, "mode must be a str (bpy.context.mode value)")

    editor = params.get("editor")
    if editor is not None and (not isinstance(editor, str) or editor not in EDITOR_BY_UI_TYPE):
        return err(400, f"unknown editor: {editor!r} (see GET /editors)")

    explicit = params.get("keymaps")
    if explicit is not None and (
        not isinstance(explicit, list) or not all(isinstance(n, str) for n in explicit)
    ):
        return err(400, "keymaps must be a list of str")

    include_generic = params.get("include_generic", editor is None)
    if not isinstance(include_generic, bool):
        return err(400, "include_generic must be a boolean")

    import bpy

    if mode is None:
        mode = getattr(bpy.context, "mode", "") or ""
    if explicit is not None:
        names = tuple(explicit)
    elif editor is not None:
        names = keymap_names_for_editor(editor, mode, include_generic) or ()
    else:
        names = keymap_names_for_context_mode(mode, include_generic)

    keymaps = keymap_reader.read_keymaps(bpy.context, names)
    # The mode only makes sense for the 3D view: a Shader Editor shortcut must
    # not switch the object to Sculpt before running.
    mode_set = CONTEXT_TO_MODE_SET.get(mode) if editor in (None, VIEW_3D) else None
    for keymap in keymaps:
        for item in keymap["keymap_items"]:
            item["command"] = _command_block(item, mode_set, editor)
    return ok({"mode": mode, "editor": editor, "keymaps": keymaps, "count": len(keymaps)})


def _command_block(
    item: dict[str, Any], mode_set: str | None, editor: str | None = None
) -> dict[str, Any]:
    """POST /command block replaying this item (operator.run + keymap args).

    `mode` is the mode_set vocabulary value (e.g. EDIT for EDIT_MESH, identity
    for Grease Pencil modes): the block is thus self-contained — operator.run
    first switches to the right mode. `editor` makes the operator run IN an area
    of that view (e.g. `node.*` in the hovered Shader Editor).
    """
    run_params: dict[str, Any] = {
        "idname": item["idname"],
        "args": dict(item["properties"]),
    }
    if mode_set is not None:
        run_params["mode"] = mode_set
    if editor is not None and editor != VIEW_3D:
        run_params["editor"] = editor
    return {"op": "operator.run", "params": run_params}


def query_editors(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Views catalog (GET /editors): ui_type, label, Blender space."""
    return ok({"editors": editors_schema()})


HANDLERS = {"query.keymap": query_keymap, "query.editors": query_editors}
