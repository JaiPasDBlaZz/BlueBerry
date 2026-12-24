# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Find a Blender area to read or act “as in that view”.

Timers, msgbus and the command queue run WITHOUT an area: `space_data`,
`region_data`… are None there and editor operators fail their poll. So we
build a `{window, area, region}` context for `bpy.context.temp_override`.

Priority to the area under the mouse (recorded by the capture modal, see core.pointer):
that is where Blender would send a shortcut. Areas are looked up again on every call
by pointer, never kept: a stale area struct would crash Blender.

THREAD: main. `bpy` is passed in or imported lazily (module importable outside Blender).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from ..core import pointer
from ..core.editors import EDITOR_BY_UI_TYPE

Override = dict[str, Any]


def find_area_override(ui_type: str | None = None) -> Override | None:
    """Context of an area: the hovered area if it fits, otherwise the first area
    of view `ui_type` (`Area.ui_type`). `ui_type=None`: the hovered area whatever
    it is, failing that the first 3D View. None if nothing fits."""
    import bpy

    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return None
    hovered = pointer.hovered()
    preferred = 0
    if hovered is not None and (ui_type is None or hovered.ui_type == ui_type):
        preferred = hovered.area_ptr
    wanted = ui_type or "VIEW_3D"
    fallback: Override | None = None
    for window in wm.windows:
        screen = window.screen
        if screen is None:
            continue
        for area in screen.areas:
            is_preferred = preferred and area.as_pointer() == preferred
            if not is_preferred and (fallback is not None or area.ui_type != wanted):
                continue
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            if region is None:
                continue
            override = {"window": window, "area": area, "region": region}
            if is_preferred:
                return override
            fallback = override
    return fallback


def refresh_hovered(windows: Any) -> None:
    """Refresh the hovered view if it changed WITHOUT a mouse move.

    The capture modal only re-reads the area when the mouse leaves its rectangle.
    Yet we often change views without moving: the area's “editor type” menu
    (3D View -> Geometry Nodes), workspace tab (Layout -> Animation, the
    recorded area disappears with the old screen). Called before every state read:
    re-reads the type of the recorded area, or failing that the area under the last
    mouse position. PURE with respect to bpy (duck typing); never raises.
    """
    hovered = pointer.hovered()
    if hovered is None:
        return
    try:
        area = _find_hovered_area(windows, hovered)
    except Exception:  # noqa: BLE001 - struct invalidated during a screen change
        return
    if area is None:
        return
    ui_type = area.ui_type
    if ui_type == hovered.ui_type or ui_type not in EDITOR_BY_UI_TYPE:
        return
    pointer.set_hovered(
        replace(hovered, ui_type=ui_type, area_type=area.type, area_ptr=area.as_pointer())
    )


def _find_hovered_area(windows: Any, hovered: pointer.HoveredArea) -> Any:
    for window in windows:
        if window.as_pointer() != hovered.window_ptr:
            continue
        screen = window.screen
        if screen is None:
            return None
        under_mouse = None
        for area in screen.areas:
            if area.as_pointer() == hovered.area_ptr:
                return area
            if (
                area.x <= hovered.x < area.x + area.width
                and area.y <= hovered.y < area.y + area.height
            ):
                under_mouse = area
        return under_mouse
    return None
