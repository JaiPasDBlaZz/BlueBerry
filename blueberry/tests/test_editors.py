# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender views (Shader Editor, Timeline, Graph…): catalog, per-view shortcuts, stream.

The Stream Deck switches to the page of the view under the mouse, and the “Blender
Shortcut” action only offers the shortcuts of the chosen view: these tests lock the
bridge-side contract (identifiers checked on Blender 5.3, view-specific keymaps,
`editor` field of the WS stream, GET /editors route).
"""

from __future__ import annotations

from blueberry.core import pointer
from blueberry.core.editors import (
    EDITOR_BY_UI_TYPE,
    EDITORS,
    GLOBAL_KEYMAPS,
    keymap_names_for_editor,
)
from blueberry.tests import test_server_command as http

# `Area.ui_type` identifiers read on Blender 5.3 (startup screens + assignment).
_VERIFIED_53 = {
    "VIEW_3D", "ShaderNodeTree", "GeometryNodeTree", "CompositorNodeTree", "TextureNodeTree",
    "TIMELINE", "DOPESHEET", "FCURVES", "DRIVERS", "NLA_EDITOR", "SEQUENCE_EDITOR",
    "CLIP_EDITOR", "IMAGE_EDITOR", "UV", "TEXT_EDITOR", "CONSOLE", "INFO", "OUTLINER",
    "PROPERTIES", "SPREADSHEET", "FILES", "ASSETS", "PREFERENCES",
}


def test_catalog_covers_every_verified_editor_once() -> None:
    ids = [e.ui_type for e in EDITORS]
    assert len(ids) == len(set(ids))
    assert set(ids) == _VERIFIED_53


def test_editor_keymaps_exclude_global_shortcuts_by_default() -> None:
    names = keymap_names_for_editor("ShaderNodeTree")
    assert names is not None and names[0] == "Node Editor"
    assert not set(GLOBAL_KEYMAPS) & set(names)
    with_global = keymap_names_for_editor("ShaderNodeTree", include_global=True)
    assert with_global is not None and with_global[-len(GLOBAL_KEYMAPS):] == GLOBAL_KEYMAPS


def test_view3d_keymaps_follow_the_mode() -> None:
    sculpt = keymap_names_for_editor("VIEW_3D", "SCULPT")
    assert sculpt is not None and sculpt[0] == "Sculpt" and "3D View" in sculpt
    assert keymap_names_for_editor("unknown") is None


def test_graph_and_timeline_get_animation_shortcuts() -> None:
    for ui_type in ("FCURVES", "TIMELINE", "DOPESHEET", "NLA_EDITOR"):
        names = keymap_names_for_editor(ui_type)
        assert names is not None and "Frames" in names and "Animation" in names


def test_pointer_notifies_only_when_the_view_changes() -> None:
    calls: list[int] = []
    unsubscribe = pointer.subscribe(lambda: calls.append(1))
    try:
        pointer.reset()
        pointer.set_hovered(pointer.HoveredArea("ShaderNodeTree", "NODE_EDITOR", 1, 10))
        pointer.set_hovered(pointer.HoveredArea("ShaderNodeTree", "NODE_EDITOR", 1, 11))
        pointer.set_hovered(pointer.HoveredArea("FCURVES", "GRAPH_EDITOR", 1, 12))
        assert len(calls) == 2  # entering the Shader Editor, then the Graph Editor
        assert pointer.hovered() is not None and pointer.hovered().ui_type == "FCURVES"
    finally:
        unsubscribe()
        pointer.reset()


def test_get_editors_route_serves_catalog_without_blender() -> None:
    with http._running() as transport:
        status, body = http._http(transport, "GET", "/editors")
    assert status == "HTTP/1.1 200 OK"
    assert body is not None
    editors = body["result"]["editors"]
    assert [e["ui_type"] for e in editors] == [e.ui_type for e in EDITORS]
    shader = next(e for e in editors if e["ui_type"] == "ShaderNodeTree")
    assert shader == {
        "ui_type": "ShaderNodeTree",
        "label": "Shader Editor",
        "space_type": "NODE_EDITOR",
    }
    assert EDITOR_BY_UI_TYPE["UV"].space_type == "IMAGE_EDITOR"


class _FakeArea:
    def __init__(self, ptr: int, ui_type: str, area_type: str, x: int, y: int) -> None:
        self.ptr, self.ui_type, self.type = ptr, ui_type, area_type
        self.x, self.y, self.width, self.height = x, y, 100, 100

    def as_pointer(self) -> int:
        return self.ptr


class _FakeWindow:
    def __init__(self, ptr: int, areas: list[_FakeArea]) -> None:
        self.ptr = ptr
        self.screen = type("Screen", (), {"areas": areas})()

    def as_pointer(self) -> int:
        return self.ptr


def test_refresh_hovered_follows_an_editor_type_switch_without_mouse_move() -> None:
    """“Editor type” menu: same area, new ui_type -> the hovered view follows."""
    from blueberry.context import areas

    view = _FakeArea(10, "VIEW_3D", "VIEW_3D", 0, 0)
    window = _FakeWindow(1, [view])
    pointer.reset()
    pointer.set_hovered(pointer.HoveredArea("VIEW_3D", "VIEW_3D", 1, 10, 50, 50))
    seen: list[str] = []
    unsubscribe = pointer.subscribe(lambda: seen.append(pointer.hovered().ui_type))
    try:
        areas.refresh_hovered([window])
        assert seen == []  # nothing changed
        view.ui_type, view.type = "GeometryNodeTree", "NODE_EDITOR"
        areas.refresh_hovered([window])
        assert seen == ["GeometryNodeTree"]
        hovered = pointer.hovered()
        assert hovered is not None and hovered.area_type == "NODE_EDITOR"
    finally:
        unsubscribe()
        pointer.reset()


def test_refresh_hovered_finds_the_area_under_the_mouse_after_a_workspace_switch() -> None:
    """Workspace tab: the recorded area disappears, we take the one under the mouse."""
    from blueberry.context import areas

    pointer.reset()
    pointer.set_hovered(pointer.HoveredArea("VIEW_3D", "VIEW_3D", 1, 10, 150, 50))
    animation = _FakeWindow(
        1,
        [
            _FakeArea(20, "VIEW_3D", "VIEW_3D", 0, 0),
            _FakeArea(21, "DOPESHEET", "DOPESHEET_EDITOR", 100, 0),
        ],
    )
    try:
        areas.refresh_hovered([animation])
        hovered = pointer.hovered()
        assert hovered is not None
        assert (hovered.ui_type, hovered.area_ptr) == ("DOPESHEET", 21)
    finally:
        pointer.reset()
