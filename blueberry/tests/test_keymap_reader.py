# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""keymap_reader tests (fake context — no bpy at runtime)."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

import pytest

from blueberry.bridge.commands import CommandExecutor
from blueberry.context import keymap_reader
from blueberry.core import keys


class FakeRnaProp:
    def __init__(self, identifier: str) -> None:
        self.identifier = identifier


class FakeBlRna:
    """Imite props.bl_rna.properties : dict {identifier: prop}."""

    def __init__(self, names: list[str]) -> None:
        self.properties = {name: FakeRnaProp(name) for name in ["rna_type", *names]}


class FakeProps:
    """Mimics item.properties: values + is_property_set (what the keymap set)."""

    def __init__(
        self, set_props: dict[str, object], unset: dict[str, object] | None = None
    ) -> None:
        self._set = set(set_props)
        self.__dict__.update(set_props)
        self.__dict__.update(unset or {})
        self.bl_rna = FakeBlRna([*set_props, *(unset or {})])

    def is_property_set(self, name: str) -> bool:
        return name in self._set


@dataclass
class FakeKMI:
    type: str
    idname: str
    value: str = "PRESS"
    ctrl: bool = False
    shift: bool = False
    alt: bool = False
    oskey: bool = False
    key_modifier: str = "NONE"
    repeat: bool = False
    active: bool = True
    map_type: str = "KEYBOARD"
    is_user_modified: bool = False
    id: int = 0
    properties: FakeProps | None = None


@dataclass
class FakeKeymap:
    name: str
    keymap_items: list[FakeKMI] = field(default_factory=list)
    space_type: str = "EMPTY"
    region_type: str = "WINDOW"
    is_modal: bool = False


@dataclass
class FakeKeyconfig:
    keymaps: list[FakeKeymap]


@dataclass
class FakeKeyconfigs:
    active: FakeKeyconfig | None


@dataclass
class FakeWM:
    keyconfigs: FakeKeyconfigs


@dataclass
class FakeContext:
    mode: str = "PAINT_GREASE_PENCIL"
    window_manager: FakeWM | None = None


def _ctx(keymaps: list[FakeKeymap]) -> FakeContext:
    return FakeContext(window_manager=FakeWM(FakeKeyconfigs(FakeKeyconfig(keymaps))))


# --- iter_keymaps -----------------------------------------------------------


def test_iter_keymaps_follows_requested_order() -> None:
    ctx = _ctx([FakeKeymap("Window"), FakeKeymap("Grease Pencil Draw Mode")])
    names = ("Grease Pencil Draw Mode", "Window")
    assert [km.name for km in keymap_reader.iter_keymaps(ctx, names)] == list(names)


def test_iter_keymaps_skips_unknown_and_modal() -> None:
    ctx = _ctx([FakeKeymap("Sculpt"), FakeKeymap("Transform Modal Map", is_modal=True)])
    found = keymap_reader.iter_keymaps(
        ctx, ("Grease Pencil Draw Mode", "Transform Modal Map", "Sculpt")
    )
    assert [km.name for km in found] == ["Sculpt"]


def test_iter_keymaps_no_keyconfig_returns_empty() -> None:
    assert keymap_reader.iter_keymaps(FakeContext(), ("Window",)) == []


# --- format_shortcut --------------------------------------------------------


def test_format_shortcut_labels() -> None:
    assert keymap_reader.format_shortcut(FakeKMI(type="F", idname="x")) == "F"
    assert (
        keymap_reader.format_shortcut(FakeKMI(type="F", idname="x", shift=True))
        == "Shift+F"
    )
    assert (
        keymap_reader.format_shortcut(
            FakeKMI(type="Z", idname="x", ctrl=True, alt=True)
        )
        == "Ctrl+Alt+Z"
    )
    assert keymap_reader.format_shortcut(FakeKMI(type="TAB", idname="x")) == "Tab"
    assert keymap_reader.format_shortcut(FakeKMI(type="NONE", idname="x")) is None


@pytest.mark.parametrize(
    ("platform", "label"),
    [
        ("linux", "Super"),
        ("win32", "Win"),
        ("darwin", "Cmd"),
        ("freebsd14", "Super"),
    ],
)
def test_format_shortcut_os_key_follows_platform(
    monkeypatch: pytest.MonkeyPatch, platform: str, label: str
) -> None:
    """The system key (`oskey`) carries the platform's name, not always “Cmd”."""
    monkeypatch.setattr(sys, "platform", platform)
    assert keys.os_key_label() == label
    item = FakeKMI(type="Z", idname="x", ctrl=True, oskey=True)
    assert keymap_reader.format_shortcut(item) == f"Ctrl+{label}+Z"


# --- read_properties / read_item -------------------------------------------


def test_read_properties_keeps_only_what_the_keymap_sets() -> None:
    """The operator's defaults must not become kwargs."""
    item = FakeKMI(
        type="F",
        idname="wm.radial_control",
        properties=FakeProps(
            {"data_path_primary": "tool_settings.gpencil_paint.brush.size"},
            unset={"zoom_path": "", "secondary_tex": False},
        ),
    )
    assert keymap_reader.read_properties(item) == {
        "data_path_primary": "tool_settings.gpencil_paint.brush.size"
    }


def test_read_properties_without_properties_is_empty() -> None:
    assert keymap_reader.read_properties(FakeKMI(type="B", idname="x")) == {}


def test_read_item_exposes_iso_fields() -> None:
    item = FakeKMI(
        type="I",
        idname="grease_pencil.insert_blank_frame",
        shift=True,
        properties=FakeProps({"all_layers": True}),
    )
    entry = keymap_reader.read_item(item)
    assert entry["idname"] == "grease_pencil.insert_blank_frame"
    assert entry["type"] == "I" and entry["value"] == "PRESS"
    assert entry["shift"] is True and entry["ctrl"] is False
    assert entry["key_modifier"] == "NONE" and entry["map_type"] == "KEYBOARD"
    assert entry["shortcut"] == "Shift+I"
    assert entry["properties"] == {"all_layers": True}


def test_read_keymaps_shape() -> None:
    ctx = _ctx(
        [FakeKeymap("Grease Pencil Draw Mode", [FakeKMI(type="B", idname="gp.erase")])]
    )
    keymaps = keymap_reader.read_keymaps(ctx, ("Grease Pencil Draw Mode",))
    assert len(keymaps) == 1
    assert keymaps[0]["name"] == "Grease Pencil Draw Mode"
    assert keymaps[0]["space_type"] == "EMPTY"
    assert [i["idname"] for i in keymaps[0]["keymap_items"]] == ["gp.erase"]


# --- find_item --------------------------------------------------------------


def _gp_ctx() -> FakeContext:
    return _ctx(
        [
            FakeKeymap(
                "Grease Pencil Draw Mode",
                [
                    FakeKMI(type="F", idname="wm.radial_control"),
                    FakeKMI(type="F", idname="wm.radial_control", shift=True),
                    FakeKMI(type="X", idname="paint.brush_colors_flip", active=False),
                ],
            ),
            FakeKeymap("3D View", [FakeKMI(type="F", idname="view3d.other")]),
        ]
    )


def test_find_item_matches_modifiers() -> None:
    found = keymap_reader.find_item(
        _gp_ctx(), ("Grease Pencil Draw Mode", "3D View"), type="F", shift=True
    )
    assert found is not None
    keymap_name, item = found
    assert keymap_name == "Grease Pencil Draw Mode"
    assert item.shift is True


def test_find_item_prefers_the_most_specific_keymap() -> None:
    found = keymap_reader.find_item(
        _gp_ctx(), ("Grease Pencil Draw Mode", "3D View"), type="F"
    )
    assert found is not None and found[0] == "Grease Pencil Draw Mode"
    # Without the mode's keymap, we fall back to the 3D view.
    fallback = keymap_reader.find_item(_gp_ctx(), ("3D View",), type="F")
    assert fallback is not None and fallback[1].idname == "view3d.other"


def test_find_item_ignores_inactive_and_unknown() -> None:
    names = ("Grease Pencil Draw Mode",)
    assert keymap_reader.find_item(_gp_ctx(), names, type="X") is None
    assert keymap_reader.find_item(_gp_ctx(), names, type="Q") is None


def test_find_item_respects_value() -> None:
    names = ("Grease Pencil Draw Mode",)
    assert keymap_reader.find_item(_gp_ctx(), names, type="F", value="RELEASE") is None


# --- validation of op params (outside Blender) -----------------------------


def test_query_keymap_rejects_bad_params() -> None:
    ex = CommandExecutor()
    assert ex.execute("query.keymap", {"mode": 5})["code"] == 400
    assert ex.execute("query.keymap", {"keymaps": "Window"})["code"] == 400
    assert ex.execute("query.keymap", {"include_generic": "oui"})["code"] == 400


def test_keymap_run_requires_type() -> None:
    result = CommandExecutor().execute("keymap.run", {})
    assert result["code"] == 400
    assert "type" in result["error"]


def test_keymap_run_rejects_non_boolean_modifier() -> None:
    result = CommandExecutor().execute("keymap.run", {"type": "F", "shift": "oui"})
    assert result["code"] == 400
    assert "shift" in result["error"]


def test_read_properties_keeps_the_settings_of_a_macro() -> None:
    """Ctrl+R: `mesh.loopcut_slide` holds the properties of its two operators."""
    cut = FakeProps({"number_cuts": 2}, {"falloff": "INVERSE_SQUARE"})
    item = FakeKMI(
        type="R",
        idname="mesh.loopcut_slide",
        properties=FakeProps({"MESH_OT_loopcut": cut, "TRANSFORM_OT_edge_slide": FakeProps({})}),
    )
    assert keymap_reader.read_properties(item) == {"MESH_OT_loopcut": {"number_cuts": 2}}


# Blender stores the modifiers as integers: 1 held, 0 released, -1 any state.


def test_integer_modifiers_as_blender_stores_them() -> None:
    item = FakeKMI(type="Z", idname="ed.undo", ctrl=1, shift=0, alt=0, oskey=0)  # type: ignore[arg-type]
    entry = keymap_reader.read_item(item)
    assert entry["ctrl"] is True and entry["shift"] is False
    assert entry["alt"] is False and entry["oskey"] is False
    assert entry["any"] is False
    assert entry["shortcut"] == "Ctrl+Z"


def test_any_modifier_item_has_no_modifier_in_its_label_and_matches_all() -> None:
    item = FakeKMI(type="F", idname="x.any", ctrl=-1, shift=-1, alt=-1, oskey=-1)  # type: ignore[arg-type]
    entry = keymap_reader.read_item(item)
    assert entry["any"] is True
    assert entry["ctrl"] is False and entry["shortcut"] == "F"
    ctx = _ctx([FakeKeymap("Object Mode", [item])])
    for ctrl in (False, True):
        found = keymap_reader.find_item(ctx, ("Object Mode",), type="F", ctrl=ctrl, shift=ctrl)
        assert found is not None and found[1] is item


def test_find_item_integer_modifiers_must_match() -> None:
    item = FakeKMI(type="Z", idname="ed.undo", ctrl=1, shift=0, alt=0, oskey=0)  # type: ignore[arg-type]
    ctx = _ctx([FakeKeymap("Object Mode", [item])])
    assert keymap_reader.find_item(ctx, ("Object Mode",), type="Z", ctrl=True) is not None
    assert keymap_reader.find_item(ctx, ("Object Mode",), type="Z") is None
    assert keymap_reader.find_item(ctx, ("Object Mode",), type="Z", ctrl=True, shift=True) is None
