# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Capturing the clicked button for “Add to deck” (fake context, no bpy)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from blueberry.streamdeck import deck_capture as dc


def _content(context: NS) -> dict | None:
    return dc.explain(context)[0]


def _prop(identifier: str, name: str, kind: str, readonly: bool = False) -> NS:
    return NS(identifier=identifier, name=name, type=kind, is_array=False, is_readonly=readonly)


class _Op:
    """Fake OperatorProperties: `values` set, `unset` left at their defaults."""

    def __init__(self, identifier: str, name: str, values: dict, unset: tuple = ()) -> None:
        props = [NS(identifier=k) for k in ("rna_type", *values, *unset)]
        self.bl_rna = NS(identifier=identifier, name=name, properties=props)
        self._set = set(values)
        for k, v in values.items():
            setattr(self, k, v)
        for k in unset:
            setattr(self, k, 0)

    def is_property_set(self, name: str) -> bool:
        return name in self._set


class _Ptr:
    """Fake RNA pointer: `base` = path from the ID, `id_data` = the ID."""

    def __init__(self, base: str, id_data: object, **values: object) -> None:
        self.base, self.id_data = base, id_data
        for k, v in values.items():
            setattr(self, k, v)

    def path_from_id(self, name: str = "") -> str:
        if not name:
            return self.base
        return f"{self.base}.{name}" if self.base else name


class _ID(_Ptr):
    def __init__(self, ref: str, **values: object) -> None:
        super().__init__("", None, **values)
        self.id_data = self
        self.ref = ref

    def __repr__(self) -> str:
        return self.ref


def test_idname() -> None:
    assert dc.op_idname("MESH_OT_bevel") == "mesh.bevel"
    assert dc.op_idname("mesh.bevel") == "mesh.bevel"


def test_operator_with_set_params() -> None:
    op = _Op("MESH_OT_bevel", "Bevel", {"segments": 3, "offset": 0.5}, unset=("profile",))
    item = _content(NS(button_operator=op))
    assert item == {"kind": "operator", "label": "Bevel",
                    "payload": {"idname": "mesh.bevel", "args": {"segments": 3, "offset": 0.5}}}


def test_tool_and_menu() -> None:
    tool = _Op("WM_OT_tool_set_by_id", "Set Tool by Name", {"name": "builtin_brush.Draw"})
    assert _content(NS(button_operator=tool)) == {
        "kind": "tool", "label": "Draw", "payload": {"idname": "builtin_brush.Draw"}}
    menu = _Op("WM_OT_call_menu_pie", "Call Pie Menu", {"name": "VIEW3D_MT_shading_pie"})
    item = _content(NS(button_operator=menu))
    assert item["kind"] == "menu" and item["payload"] == {"idname": "VIEW3D_MT_shading_pie"}
    assert item["label"] == "Shading pie"


def test_view_checkbox_becomes_toggle() -> None:
    screen = _ID("bpy.data.screens['Layout']")
    space = _Ptr("areas[3].spaces[0]", screen)
    shading = _Ptr("areas[3].spaces[0].shading", screen, show_xray=True)
    prop = _prop("show_xray", "X-Ray", "BOOLEAN")
    ctx = NS(button_pointer=shading, button_prop=prop, space_data=space)
    assert _content(ctx) == {"kind": "property", "label": "X-Ray",
                               "payload": {"path": "space_data.shading.show_xray"}}


def test_active_object_enum_keeps_the_value() -> None:
    cube = _ID("bpy.data.objects['Cube']", display_type="WIRE")
    prop = _prop("display_type", "Display As", "ENUM")
    ctx = NS(button_pointer=cube, button_prop=prop, active_object=cube)
    assert _content(ctx)["payload"] == {"path": "active_object.display_type", "value": "WIRE"}


def test_scene_tool_setting() -> None:
    scene = _ID("bpy.data.scenes['Scene']")
    ts = _Ptr("tool_settings", scene)
    sculpt = _Ptr("tool_settings.sculpt", scene, use_symmetry_x=True)
    prop = _prop("use_symmetry_x", "X", "BOOLEAN")
    ctx = NS(button_pointer=sculpt, button_prop=prop, tool_settings=ts, scene=scene)
    assert _content(ctx)["payload"] == {"path": "tool_settings.sculpt.use_symmetry_x"}


def test_other_id_in_bpy_data_and_nothing_otherwise() -> None:
    mat = _ID("bpy.data.materials['Red']", use_backface_culling=False)
    prop = _prop("use_backface_culling", "Backface", "BOOLEAN")
    ctx = NS(button_pointer=mat, button_prop=prop)
    path = "bpy.data.materials['Red'].use_backface_culling"
    assert _content(ctx)["payload"] == {"path": path}
    assert _content(NS()) is None
    readonly = _prop("name", "Name", "STRING", readonly=True)
    assert _content(NS(button_pointer=mat, button_prop=readonly)) is None


def test_active_brush_essentials_and_user() -> None:
    ref = NS(asset_library_type="ESSENTIALS", asset_library_identifier="",
             relative_asset_identifier="brushes/essentials_brushes-mesh_sculpt.blend/Brush/Clay")
    ctx = NS(mode="SCULPT", tool_settings=NS(sculpt=NS(brush_asset_reference=ref,
                                                           brush=NS(name="Clay"))))
    item = dc.from_brush(ctx)
    assert item is not None and item["kind"] == "brush_asset" and item["label"] == "Clay"
    assert item["payload"]["mode"] == "SCULPT"
    user = NS(asset_library_type="CUSTOM", asset_library_identifier="My brushes",
              relative_asset_identifier="brushes.blend/Brush/Ink")
    ctx = NS(mode="PAINT_VERTEX", tool_settings=NS(vertex_paint=NS(brush_asset_reference=user,
                                                                   brush=None)))
    item = dc.from_brush(ctx)
    assert item is not None and item["label"] == "Ink"
    assert item["payload"]["asset_library_identifier"] == "My brushes"
    assert item["payload"]["mode"] == "VERTEX_PAINT"
    assert dc.from_brush(NS(mode="OBJECT", tool_settings=NS())) is None


def test_asset_shelf_brush_button_becomes_brush_asset() -> None:
    rel = "brushes/essentials_brushes-mesh_sculpt.blend/Brush/Clay Strips"
    op = _Op("BRUSH_OT_asset_activate", "Activate Brush Asset",
             {"asset_library_type": "ESSENTIALS", "relative_asset_identifier": rel})
    item = _content(NS(button_operator=op, mode="SCULPT"))
    assert item is not None and item["kind"] == "brush_asset" and item["label"] == "Clay Strips"
    assert item["payload"]["relative_asset_identifier"] == rel
    assert item["payload"]["mode"] == "SCULPT"


def test_windows_identifiers_use_forward_slashes(monkeypatch: pytest.MonkeyPatch) -> None:
    # Blender writes the identifier with the separator of the system; the preview keys,
    # the name and the plugin expect `/`.
    rel = "brushes/essentials_brushes-mesh_sculpt.blend/Brush/Clay Strips"
    native = rel.replace("/", "\\")
    assert dc.portable_identifier(native, "\\") == rel
    assert dc.portable_identifier(rel, "\\") == rel
    assert dc.portable_identifier("a.blend/Brush/Back\\slash", "/") == "a.blend/Brush/Back\\slash"
    monkeypatch.setattr(dc.os, "sep", "\\")
    monkeypatch.setattr(dc.portable_identifier, "__defaults__", ("\\",))
    ref = NS(asset_library_type="ESSENTIALS", asset_library_identifier="",
             relative_asset_identifier=native)
    ctx = NS(mode="SCULPT", tool_settings=NS(sculpt=NS(brush_asset_reference=ref, brush=None)))
    item = dc.from_brush(ctx)
    assert item is not None and item["label"] == "Clay Strips"
    assert item["payload"]["relative_asset_identifier"] == rel
    op = _Op("BRUSH_OT_asset_activate", "Activate Brush Asset",
             {"asset_library_type": "ESSENTIALS", "relative_asset_identifier": native})
    item = _content(NS(button_operator=op, mode="SCULPT"))
    assert item is not None and item["label"] == "Clay Strips"
    assert item["payload"]["relative_asset_identifier"] == rel
    group = "nodes/geometry_nodes_essentials.blend/NodeTree/Array"
    args = {"asset_library_type": "ESSENTIALS",
            "relative_asset_identifier": group.replace("/", "\\")}
    op = _Op("OBJECT_OT_modifier_add_node_group", "Add Modifier", args)
    item = _content(NS(button_operator=op))
    assert item is not None and item["kind"] == "node_group" and item["label"] == "Array"
    assert item["payload"]["relative_asset_identifier"] == group


def test_reason_when_nothing_is_captured() -> None:
    mat = _ID("bpy.data.materials['Red']")
    assert dc.explain(NS()) == (None, None)
    ro = _prop("name", "Name", "STRING", readonly=True)
    assert dc.explain(NS(button_pointer=mat, button_prop=ro))[1] == "read-only value"
    lost = _Ptr("x", None, v=1)  # no ID: path not found
    item, reason = dc.explain(NS(button_pointer=lost, button_prop=_prop("v", "V", "INT")))
    assert item is None and reason is not None and reason.startswith("path not found")


def test_active_brush_setting_and_preferences() -> None:
    brush = _ID("bpy.data.brushes['Clay', '/lib.blend']", size=50)
    ctx = NS(mode="SCULPT", tool_settings=NS(sculpt=NS(brush=brush)))
    assert _content(NS(**vars(ctx), button_pointer=brush,
                         button_prop=_prop("size", "Radius", "INT")))["payload"] == {
        "path": "tool_settings.sculpt.brush.size", "value": 50}
    view = NS(id_data=None, ui_scale=1.0)
    prefs = NS(bl_rna=NS(properties=[NS(identifier="rna_type"), NS(identifier="view")]),
               view=view)
    item = _content(NS(preferences=prefs, button_pointer=view,
                         button_prop=_prop("ui_scale", "Resolution Scale", "FLOAT")))
    assert item["payload"] == {"path": "preferences.view.ui_scale", "value": 1.0}


def test_offered_menus_editor_first() -> None:
    menus = [("TOPBAR_MT_file", "File"), ("VIEW3D_MT_add", "Add"), ("NODE_MT_add", "Add"),
             ("VIEW3D_MT_lattice_add", "Lattice"), ("BCB_MT_deck_add", "Add to deck"),
             ("VIEW3D_MT_nolabel", ""), ("VIEW3D_PT_tools", "Tools")]
    got = dc.menu_choices(menus, "VIEW_3D")
    assert [i for i, _ in got] == ["VIEW3D_MT_add", "VIEW3D_MT_lattice_add", "NODE_MT_add",
                                   "TOPBAR_MT_file"]
    assert got[0][1] == "Add (VIEW3D_MT_add)"


def test_submenus_read_back_from_draw() -> None:
    class Add:
        @staticmethod
        def draw(self: object, context: object) -> None:
            layout = self.layout  # type: ignore[attr-defined]
            layout.operator("object.empty_add").type = "PLAIN"
            col = layout.column()
            col.menu("VIEW3D_MT_mesh_add", text="Mesh")
            layout.menu_contents("EXTRA_MT_inline")
            layout.menu("VIEW3D_MT_mesh_add")

    class Inline:
        @staticmethod
        def draw(self: object, context: object) -> None:
            self.layout.menu("VIEW3D_MT_lattice_add")  # type: ignore[attr-defined]
            raise RuntimeError("incomplete context")

    classes = {"VIEW3D_MT_add": Add, "EXTRA_MT_inline": Inline}
    got = dc.menu_children(classes.get, "VIEW3D_MT_add", NS())
    assert got == ["VIEW3D_MT_mesh_add", "VIEW3D_MT_lattice_add"]
    assert dc.editor_menus("VIEW_3D") == "VIEW3D_MT_editor_menus"
    assert dc.editor_menus("???") is None


# --- data-blocks and Asset Browser --------------------------------------------------


def _block(rna: str, name: str, **values: object) -> NS:
    return NS(bl_rna=NS(identifier=rna), name=name, **values)


def _reference(item: dict | None) -> tuple:
    assert item is not None
    p = item["payload"]
    return (item["kind"], p["asset_library_type"], p["asset_library_identifier"],
            p["relative_asset_identifier"])


def test_datablock_fields() -> None:
    red = _block("Material", "Red/2")
    slot = NS(material=red)
    link = NS(button_pointer=slot, button_prop=_prop("material", "Material", "POINTER"))
    name = NS(button_pointer=red, button_prop=_prop("name", "Name", "STRING"))
    for context in (link, name):
        assert _reference(_content(context)) == ("material", "LOCAL", "", "Material/Red/2")
    empty = NS(button_pointer=NS(material=None), button_prop=link.button_prop)
    assert dc.explain(empty) == (None, "list or link to a data-block, not a value")
    world = NS(button_pointer=NS(world=_block("World", "W")),
               button_prop=_prop("world", "World", "POINTER"))
    assert _content(world) is None


def test_node_groups_of_the_file() -> None:
    group = _block("GeometryNodeTree", "Scatter", is_modifier=True, is_tool=True)
    assert _reference(dc.from_datablock(group)) == (
        "node_group", "LOCAL", "", "NodeTree/Scatter")
    tool = _block("GeometryNodeTree", "T", is_modifier=False, is_tool=True)
    assert dc.from_datablock(tool) is None
    assert dc.from_datablock(_block("ShaderNodeTree", "S", is_embedded_data=True)) is None


def test_node_group_of_an_add_menu() -> None:
    rel = "nodes/geometry_nodes_essentials.blend/NodeTree/Array"
    args = {"asset_library_type": "ESSENTIALS", "relative_asset_identifier": rel}
    op = _Op("OBJECT_OT_modifier_add_node_group", "Add Modifier", args)
    assert _reference(_content(NS(button_operator=op))) == ("node_group", "ESSENTIALS", "", rel)
    local = _Op("OBJECT_OT_modifier_add_node_group", "Add Modifier", {"session_uid": 12})
    assert _content(NS(button_operator=local))["kind"] == "operator"


_ROOTS = ("/blender/assets", {"Mine": "/home/me/lib"})


def _asset(id_type: str, name: str, file: str, lib: str = "CUSTOM", **values: object) -> NS:
    owner = NS(type=lib, user_library=NS(name="Mine") if lib == "CUSTOM" else None)
    return NS(**{"id_type": id_type, "name": name, "full_library_path": file, "local_id": None,
                 "is_online": False, "owner_asset_library": owner, "metadata": {}, **values})


def test_asset_browser_references() -> None:
    red = _asset("MATERIAL", "Red", "/home/me/lib/sub/mats.blend")
    assert _reference(dc.from_asset(red, *_ROOTS)) == (
        "material", "CUSTOM", "Mine", "sub/mats.blend/Material/Red")
    chair = _asset("OBJECT", "Chair", "/home/me/lib/props.blend")
    assert _reference(dc.from_asset(chair, *_ROOTS))[3] == "props.blend/Object/Chair"
    local = _asset("OBJECT", "Cube", "", "LOCAL", local_id=_block("Object", "Cube"))
    assert _reference(dc.from_asset(local, *_ROOTS)) == ("object", "LOCAL", "", "Object/Cube")
    brush = _asset("BRUSH", "Clay", "/blender/assets/brushes/b.blend", "ESSENTIALS",
                   metadata={"use_paint_sculpt": 1})
    item = dc.from_asset(brush, *_ROOTS)
    assert _reference(item) == ("brush_asset", "ESSENTIALS", "", "brushes/b.blend/Brush/Clay")
    assert item["payload"]["mode"] == "SCULPT"


def test_asset_browser_offers_nothing_without_an_action() -> None:
    file = "/home/me/lib/a.blend"
    assert dc.from_asset(None, *_ROOTS) is None
    assert dc.from_asset(_asset("WORLD", "Sky", file), *_ROOTS) is None
    assert dc.from_asset(_asset("MATERIAL", "Red", file, is_online=True), *_ROOTS) is None
    assert dc.from_asset(_asset("MATERIAL", "Red", "/elsewhere/a.blend"), *_ROOTS) is None
    assert dc.from_asset(_asset("MATERIAL", "Red", file, "ONLINE_ESSENTIALS"), *_ROOTS) is None
    assert dc.from_asset(_asset("BRUSH", "Clay", file), *_ROOTS) is None


def test_asset_browser_node_groups_by_type() -> None:
    def offered(**metadata: int) -> bool:
        asset = _asset("NODETREE", "G", "/home/me/lib/a.blend", metadata=metadata)
        return dc.from_asset(asset, *_ROOTS) is not None

    assert offered(type=0) and offered(type=1) and offered(type=3)
    assert offered(type=3, geometry_node_asset_traits_flag=64 | 1)
    assert not offered(type=3, geometry_node_asset_traits_flag=1 | 8 | 128)
    assert not offered(type=9) and not offered()
