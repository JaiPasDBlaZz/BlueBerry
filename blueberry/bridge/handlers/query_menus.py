# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler query.menus: `_types_query` preset for menus (→ wm.call_menu).

Preset of the types introspection engine: lists the registered subclasses of
bpy.types.Menu (bl_idname, label, doc link). The “run” counterpart is `menu.call`
(`_ops_run` preset on top of wm.call_menu).
"""

from __future__ import annotations

from typing import Any

from ...bridge.handlers import _types_query
from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    err,
    ok,
)


def query_menus(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Registered Blender menus usable with wm.call_menu (≡ menu.call).

    params : prefix (optional str) — filters bl_idnames starting with this prefix
             (e.g. "VIEW3D_MT" for the 3D view menus).
    """
    prefix = params.get("prefix")
    if prefix is not None and not isinstance(prefix, str):
        return err(400, "prefix must be a str")

    menus = _types_query.list_subclasses("Menu", prefix)
    return ok({"menus": menus, "count": len(menus)})


HANDLERS = {"query.menus": query_menus}
