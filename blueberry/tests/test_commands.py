# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""CommandExecutor tests (generic dispatch), without Blender.

No more allowlist: operator.run / property.set / property.adjust are generic.
Here we check the dispatch mechanics and the validations returning 400 BEFORE any
bpy import (hence testable headless). The branches that touch bpy (real
execution, ensure_mode, query.ops introspection) are covered manually in Blender.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from blueberry.bridge.commands import CommandExecutor
from blueberry.bridge.handlers import _ops_run, _shared
from blueberry.bridge.handlers.query_radial import build_catalog
from blueberry.bridge.modes import MODE_SET_TO_CONTEXT, modes_schema
from blueberry.core.values import to_json as jsonable

# --- dispatch mechanics ------------------------------------------------------


def test_scripts_are_refused_until_the_user_allows_them(tmp_path: Path) -> None:
    script = tmp_path / "s.py"
    script.write_text("print('ran')")
    ex = CommandExecutor()
    for op, params in (
        ("script.run", {"path": str(script)}),
        ("operator.run", {"idname": "script.python_file_run", "args": {"filepath": str(script)}}),
        ("operator.run", {"idname": "script.execute_preset"}),
    ):
        result = ex.execute(op, params)
        assert result["code"] == 403 and "Allow clients to run scripts" in result["error"], op
    ex.allow_scripts(True)
    assert ex.execute("script.run", {"path": str(script) + "x"})["code"] == 400  # past the door
    assert CommandExecutor(allow_scripts=True).execute("script.run", {})["code"] == 400


def test_unknown_op_returns_400() -> None:
    result = CommandExecutor().execute("does.not.exist", {})
    assert result["status"] == "error"
    assert result["code"] == 400
    assert result["op"] == "does.not.exist"


def test_core_ops_registered() -> None:
    ops = CommandExecutor().ops
    for op in (
        "mode.set",
        "operator.run",
        "property.set",
        "property.adjust",
        "property.get",
        "object.set_active",
        "material.apply",
        "object.add",
        "node_group.add",
        "brush.activate",
        "menu.call",
        "query.ops",
        "query.menus",
        "query.radial_controls",
        "query.keymap",
        "keymap.run",
        "script.run",
    ):
        assert op in ops


def test_handler_result_passthrough_and_op_injected() -> None:
    ex = CommandExecutor()
    ex._handlers["test.echo"] = lambda params: {  # type: ignore[index]
        "status": "ok",
        "code": 200,
        "result": params,
    }
    result = ex.execute("test.echo", {"x": 1})
    assert result == {"status": "ok", "code": 200, "result": {"x": 1}, "op": "test.echo"}


def test_handler_exception_isolated_as_500() -> None:
    ex = CommandExecutor()

    def boom(_params: dict) -> dict:
        raise RuntimeError("kaboom")

    ex._handlers["test.boom"] = boom  # type: ignore[index]
    result = ex.execute("test.boom", {})
    assert result["status"] == "error"
    assert result["code"] == 500
    assert "kaboom" in result["error"]
    assert result["op"] == "test.boom"


def test_on_executed_called_on_unknown_op() -> None:
    seen: list[tuple[str, int]] = []
    ex = CommandExecutor(on_executed=lambda op, params, result: seen.append((op, result["code"])))
    ex.execute("does.not.exist", {})
    assert seen == [("does.not.exist", 400)]


def test_on_executed_called_on_success() -> None:
    seen: list[dict] = []
    ex = CommandExecutor(on_executed=lambda op, params, result: seen.append(result))
    ex._handlers["test.ok"] = lambda _p: {"status": "ok", "code": 200}  # type: ignore[index]
    ex.execute("test.ok", {"a": 1})
    assert seen and seen[0]["status"] == "ok"


def test_on_executed_failure_does_not_break_execute() -> None:
    def boom(_op: str, _p: dict, _r: dict) -> None:
        raise RuntimeError("ui down")

    ex = CommandExecutor(on_executed=boom)
    result = ex.execute("does.not.exist", {})
    assert result["code"] == 400


def test_handler_does_not_override_explicit_op() -> None:
    ex = CommandExecutor()
    ex._handlers["test.keepsop"] = lambda _p: {  # type: ignore[index]
        "status": "ok",
        "code": 200,
        "op": "custom",
    }
    assert ex.execute("test.keepsop", {})["op"] == "custom"


# --- operator.run (generic: any bpy.ops.*) ---------------------------------


def test_operator_run_missing_idname_400() -> None:
    result = CommandExecutor().execute("operator.run", {})
    assert result["code"] == 400
    assert "idname" in result["error"]


def test_operator_run_bad_idname_format_400() -> None:
    for idname in ("object", "a.b.c", "object."):
        result = CommandExecutor().execute("operator.run", {"idname": idname})
        assert result["code"] == 400, idname
        assert "idname" in result["error"]


def test_operator_run_unknown_operator_400(monkeypatch: pytest.MonkeyPatch) -> None:
    """`bpy.ops` hands out a callable for any name: `get_rna_type` tells the real ones."""

    class Operator:
        def __init__(self, idname: str) -> None:
            self.idname = idname

        def get_rna_type(self) -> None:
            if self.idname != "object.shade_smooth":
                raise KeyError(self.idname)

        def __call__(self, *_args: object, **_kwargs: object) -> set[str]:
            raise AssertionError("an unknown operator must not be called")

    class Family:
        def __init__(self, name: str) -> None:
            self.name = name

        def __getattr__(self, op: str) -> Operator:
            return Operator(f"{self.name}.{op}")

    ops = type("Ops", (), {"__getattr__": lambda _self, name: Family(name)})()
    monkeypatch.setitem(sys.modules, "bpy", types.SimpleNamespace(ops=ops))
    for idname in ("nope.nope", "object.nope"):
        res = CommandExecutor().execute("operator.run", {"idname": idname})
        assert res["code"] == 400 and idname in res["error"]
    func, error = _ops_run.resolve_operator("object", "shade_smooth")
    assert func is not None and error is None


def test_mode_set_mode_the_object_does_not_have_409(monkeypatch: pytest.MonkeyPatch) -> None:
    def mode_set(**_kwargs: object) -> set[str]:
        raise TypeError('enum "POSE" not found in (\'OBJECT\', \'EDIT\')')

    bpy = types.SimpleNamespace(
        context=types.SimpleNamespace(active_object=object(), mode="OBJECT"),
        ops=types.SimpleNamespace(object=types.SimpleNamespace(mode_set=mode_set)),
    )
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setattr(_shared, "find_view3d_override", lambda: None)
    res = CommandExecutor().execute("mode.set", {"mode": "POSE"})
    assert res["code"] == 409 and "POSE" in res["error"]


def test_operator_run_args_not_dict_400() -> None:
    result = CommandExecutor().execute(
        "operator.run", {"idname": "object.shade_smooth", "args": [1, 2]}
    )
    assert result["code"] == 400
    assert "args" in result["error"]


def test_operator_run_bad_mode_type_400() -> None:
    result = CommandExecutor().execute(
        "operator.run", {"idname": "object.shade_smooth", "mode": 5}
    )
    assert result["code"] == 400
    assert "mode" in result["error"]


# --- property.set / property.adjust / property.get (generic) ----------------


def test_property_get_missing_path_400() -> None:
    result = CommandExecutor().execute("property.get", {})
    assert result["code"] == 400
    assert "path" in result["error"]


def test_property_set_missing_path_400() -> None:
    result = CommandExecutor().execute("property.set", {"value": 1})
    assert result["code"] == 400
    assert "path" in result["error"]


def test_property_set_missing_value_400() -> None:
    result = CommandExecutor().execute("property.set", {"path": "object.location"})
    assert result["code"] == 400
    assert "value" in result["error"]


def test_property_adjust_missing_path_400() -> None:
    result = CommandExecutor().execute("property.adjust", {"delta": 1})
    assert result["code"] == 400
    assert "path" in result["error"]


def test_property_adjust_needs_delta_or_factor_400() -> None:
    result = CommandExecutor().execute(
        "property.adjust", {"path": "tool_settings.sculpt.brush.size"}
    )
    assert result["code"] == 400


def test_property_adjust_bad_delta_type_400() -> None:
    result = CommandExecutor().execute(
        "property.adjust", {"path": "x.y", "delta": "lots"}
    )
    assert result["code"] == 400
    assert "delta" in result["error"]


# --- query.radial_controls --------------------------------------------------


def test_radial_catalog_size_block_matches_blender_5_1() -> None:
    """Golden: the SCULPT.size block reproduces the radial_control_properties helper.

    Source of truth = Blender 5.1's keymap_data/blender_default.py (checked live).
    """
    cat = build_catalog(["SCULPT"])
    size = cat["SCULPT"]["size"]
    assert size["idname"] == "wm.radial_control"
    assert size["mode"] == "SCULPT"
    args = size["args"]
    assert args["data_path_primary"] == "tool_settings.sculpt.brush.size"
    # data_path_secondary / use_secondary => unified PER MODE (Blender 5.x), not global.
    assert args["data_path_secondary"] == "tool_settings.sculpt.unified_paint_settings.size"
    assert args["use_secondary"] == "tool_settings.sculpt.unified_paint_settings.use_unified_size"


def test_radial_catalog_unified_path_is_per_mode() -> None:
    """The fixed trap: each mode points to its OWN unified_paint_settings."""
    cat = build_catalog(["SCULPT", "TEXTURE_PAINT", "VERTEX_PAINT", "WEIGHT_PAINT"])
    paints = {
        "SCULPT": "sculpt",
        "TEXTURE_PAINT": "image_paint",
        "VERTEX_PAINT": "vertex_paint",
        "WEIGHT_PAINT": "weight_paint",
    }
    for mode, paint in paints.items():
        sec = cat[mode]["size"]["args"]["use_secondary"]
        assert sec == f"tool_settings.{paint}.unified_paint_settings.use_unified_size"


def test_radial_catalog_controls_per_mode() -> None:
    cat = build_catalog(["SCULPT", "TEXTURE_PAINT", "WEIGHT_PAINT"])
    # weight_paint: no rotation, but a Ctrl+F on the weight.
    assert set(cat["WEIGHT_PAINT"]) == {"size", "strength", "weight"}
    # sculpt: rotation => + angle.
    assert set(cat["SCULPT"]) == {"size", "strength", "angle"}
    # image_paint : rotation + secondary_rotation => + angle + mask_angle.
    assert set(cat["TEXTURE_PAINT"]) == {"size", "strength", "angle", "mask_angle"}


def test_radial_catalog_grease_pencil_modes() -> None:
    """The 4 GP modes, modelled on the Blender 5.1 keymap."""
    cat = build_catalog(
        [
            "PAINT_GREASE_PENCIL",
            "SCULPT_GREASE_PENCIL",
            "VERTEX_GREASE_PENCIL",
            "WEIGHT_GREASE_PENCIL",
        ]
    )
    # GP draw: the keymap passes ONLY data_path_primary (no unified).
    draw_size = cat["PAINT_GREASE_PENCIL"]["size"]["args"]
    assert draw_size == {"data_path_primary": "tool_settings.gpencil_paint.brush.size"}
    assert set(cat["PAINT_GREASE_PENCIL"]) == {"size", "strength"}
    # GP sculpt/vertex: full template, unified per paint, no angle.
    assert set(cat["SCULPT_GREASE_PENCIL"]) == {"size", "strength"}
    assert (
        cat["SCULPT_GREASE_PENCIL"]["size"]["args"]["use_secondary"]
        == "tool_settings.gpencil_sculpt_paint.unified_paint_settings.use_unified_size"
    )
    assert set(cat["VERTEX_GREASE_PENCIL"]) == {"size", "strength"}
    # GP weight: + the “weight” Ctrl+F.
    assert set(cat["WEIGHT_GREASE_PENCIL"]) == {"size", "strength", "weight"}
    weight = cat["WEIGHT_GREASE_PENCIL"]["weight"]["args"]
    assert weight["data_path_primary"] == "tool_settings.gpencil_weight_paint.brush.weight"
    assert (
        weight["use_secondary"]
        == "tool_settings.gpencil_weight_paint.unified_paint_settings.use_unified_weight"
    )


def test_radial_catalog_blender_5_3_toggles_on_brush() -> None:
    """Golden 5.3: `use_unified_*` is on the brush (unified's one is deprecated).

    Regression: pointing use_secondary at unified_paint_settings.use_unified_size (always
    False in 5.3) edited brush.size while Blender paints with unified.size.
    """
    cat = build_catalog(["SCULPT", "VERTEX_PAINT", "WEIGHT_PAINT"], toggles_on_brush=True)
    size = cat["SCULPT"]["size"]["args"]
    assert size["data_path_primary"] == "tool_settings.sculpt.brush.size"
    assert size["data_path_secondary"] == "tool_settings.sculpt.unified_paint_settings.size"
    assert size["use_secondary"] == "tool_settings.sculpt.brush.use_unified_size"
    strength = cat["SCULPT"]["strength"]["args"]
    assert strength["use_secondary"] == "tool_settings.sculpt.brush.use_unified_strength"
    weight = cat["WEIGHT_PAINT"]["weight"]["args"]
    assert weight["use_secondary"] == "tool_settings.weight_paint.brush.use_unified_weight"
    # Color: the override test follows the brush too; the value stays on unified.
    vp = cat["VERTEX_PAINT"]["size"]["args"]
    vp_brush = "tool_settings.vertex_paint.brush"
    vp_unified = "tool_settings.vertex_paint.unified_paint_settings"
    assert vp["fill_color_override_test_path"] == f"{vp_brush}.use_unified_color"
    assert vp["fill_color_override_path"] == f"{vp_unified}.color"


def test_radial_catalog_blender_5_3_gp_draw_uses_template() -> None:
    """5.3: GP draw goes through _template_paint_radial_control (full unified)."""
    cat = build_catalog(["PAINT_GREASE_PENCIL"], toggles_on_brush=True)
    assert set(cat["PAINT_GREASE_PENCIL"]) == {"size", "strength"}
    size = cat["PAINT_GREASE_PENCIL"]["size"]["args"]
    assert size["data_path_primary"] == "tool_settings.gpencil_paint.brush.size"
    assert size["data_path_secondary"] == "tool_settings.gpencil_paint.unified_paint_settings.size"
    assert size["use_secondary"] == "tool_settings.gpencil_paint.brush.use_unified_size"


def test_radial_block_is_operator_run_ready() -> None:
    """A block is sent back as is to operator.run: idname/args/mode keys present."""
    block = build_catalog(["SCULPT"])["SCULPT"]["strength"]
    assert set(block) >= {"idname", "args", "mode"}
    assert block["idname"] == "wm.radial_control"


def test_query_radial_bad_mode_400() -> None:
    # OBJECT has no radial controls: 400 before any bpy import.
    result = CommandExecutor().execute("query.radial_controls", {"mode": "OBJECT"})
    assert result["code"] == 400


def test_query_radial_non_str_mode_400() -> None:
    result = CommandExecutor().execute("query.radial_controls", {"mode": 5})
    assert result["code"] == 400
    assert "mode" in result["error"]


def test_query_radial_all_modes_headless() -> None:
    """Without bpy, the handler still returns the catalog (without live annotation)."""
    result = CommandExecutor().execute("query.radial_controls", {})
    assert result["status"] == "ok"
    assert set(result["result"]) == {
        "SCULPT",
        "TEXTURE_PAINT",
        "VERTEX_PAINT",
        "WEIGHT_PAINT",
        "PAINT_GREASE_PENCIL",
        "SCULPT_GREASE_PENCIL",
        "VERTEX_GREASE_PENCIL",
        "WEIGHT_GREASE_PENCIL",
    }


# --- mode.set ---------------------------------------------------------------


def test_mode_set_missing_mode_400() -> None:
    result = CommandExecutor().execute("mode.set", {})
    assert result["code"] == 400


def test_mode_set_invalid_mode_400() -> None:
    result = CommandExecutor().execute("mode.set", {"mode": "TELEPORT"})
    assert result["code"] == 400
    assert "unknown" in result["error"]


@pytest.mark.parametrize("mode", [["OBJECT"], {"mode": "OBJECT"}, 3, True])
def test_mode_set_mode_of_another_json_type_400(mode: object) -> None:
    result = CommandExecutor().execute("mode.set", {"mode": mode})
    assert result["code"] == 400


# --- query.ops / object.set_active ------------------------------------------


def test_query_ops_bad_category_type_400() -> None:
    result = CommandExecutor().execute("query.ops", {"category": 123})
    assert result["code"] == 400
    assert "category" in result["error"]


def test_object_set_active_missing_name_400() -> None:
    result = CommandExecutor().execute("object.set_active", {})
    assert result["code"] == 400
    assert "name" in result["error"]


def test_menu_call_missing_name_400() -> None:
    result = CommandExecutor().execute("menu.call", {})
    assert result["code"] == 400
    assert "name" in result["error"]


def _fake_bpy(
    called: list[str], *, background: bool, windows: tuple[object, ...]
) -> types.SimpleNamespace:
    class Operator:
        def __init__(self, idname: str) -> None:
            self.idname = idname

        def get_rna_type(self) -> types.SimpleNamespace:
            return types.SimpleNamespace(properties={})

        def __call__(self, *_args: object, **_kwargs: object) -> set[str]:
            called.append(self.idname)
            return {"FINISHED"}

    class Family:
        def __init__(self, name: str) -> None:
            self.name = name

        def __getattr__(self, op: str) -> Operator:
            return Operator(f"{self.name}.{op}")

    return types.SimpleNamespace(
        app=types.SimpleNamespace(background=background),
        context=types.SimpleNamespace(
            mode="OBJECT", window_manager=types.SimpleNamespace(windows=windows)
        ),
        ops=type("Ops", (), {"__getattr__": lambda _self, name: Family(name)})(),
    )


_WINDOW = types.SimpleNamespace(screen=None)


@pytest.mark.parametrize(
    ("background", "windows"),
    [(True, (_WINDOW,)), (False, ())],  # `blender -b` still lists a window
)
def test_interface_operators_without_window_409(
    monkeypatch: pytest.MonkeyPatch, background: bool, windows: tuple[object, ...]
) -> None:
    """Regression: opening a menu without a window crashed Blender."""
    called: list[str] = []
    bpy = _fake_bpy(called, background=background, windows=windows)
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    ex = CommandExecutor()
    res = ex.execute("menu.call", {"name": "VIEW3D_MT_object"})
    assert res["code"] == 409 and "window" in res["error"]
    for idname in ("wm.call_menu", "wm.call_menu_pie", "wm.call_panel", "wm.search_menu"):
        for execute in (False, True):
            res = ex.execute("operator.run", {"idname": idname, "execute": execute})
            assert res["code"] == 409 and idname in res["error"]
    assert called == []
    # The other operators keep working without a window.
    assert ex.execute("operator.run", {"idname": "object.shade_smooth"})["code"] == 200
    assert called == ["object.shade_smooth"]


def test_menu_call_with_window(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[str] = []
    bpy = _fake_bpy(called, background=False, windows=(_WINDOW,))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    res = CommandExecutor().execute("menu.call", {"name": "VIEW3D_MT_object"})
    assert res["code"] == 200 and called == ["wm.call_menu"]


# --- jsonable (pure function) -----------------------------------------------


def test_jsonable_primitives_passthrough() -> None:
    assert jsonable(1) == 1
    assert jsonable(1.5) == 1.5
    assert jsonable(True) is True
    assert jsonable("x") == "x"
    assert jsonable(None) is None


def test_jsonable_converts_sequences() -> None:
    assert jsonable((1, 2, 3)) == [1, 2, 3]
    assert jsonable([[1, 2], [3, 4]]) == [[1, 2], [3, 4]]


# --- modes_schema (mode metadata) -------------------------------------------


def test_modes_schema_shape() -> None:
    schema = modes_schema()
    assert set(schema) == {"modes", "context_to_mode", "brush_modes"}
    assert schema["modes"] == sorted(MODE_SET_TO_CONTEXT)
    # context_to_mode maps a bpy.context.mode value to the mode_set vocab.
    assert schema["context_to_mode"]["PAINT_VERTEX"] == "VERTEX_PAINT"
    assert schema["brush_modes"]["SCULPT"] == "SCULPT"


def test_modes_schema_is_json_serialisable() -> None:
    import json

    json.dumps(modes_schema())


def test_multi_value_enums_become_sets() -> None:
    from types import SimpleNamespace as Ns

    from blueberry.bridge.handlers._shared import enum_flags_to_sets

    flag, plain = Ns(is_enum_flag=True), Ns(is_enum_flag=False)
    assert enum_flags_to_sets(["VERT", "EDGE"], flag) == {"VERT", "EDGE"}
    assert enum_flags_to_sets([1.0, 2.0], plain) == [1.0, 2.0]
    assert enum_flags_to_sets(["X"], None) == ["X"]
    macro = Ns(fixed_type=Ns(properties={"snap_elements": flag}))
    assert enum_flags_to_sets({"snap_elements": ["FACE"], "value": [0]}, macro) == {
        "snap_elements": {"FACE"},
        "value": [0],
    }


# --- operator arguments and Python internals ---------------------------------


def test_operator_refusing_its_arguments_400(monkeypatch: pytest.MonkeyPatch) -> None:
    from blueberry.bridge.handlers import _ops_run

    def operator(_exec_ctx: str, **_kwargs: object) -> set[str]:
        raise TypeError('Converting py args to operator properties: enum "NOPE" not found')

    monkeypatch.setitem(sys.modules, "bpy", types.SimpleNamespace())
    monkeypatch.setattr(_ops_run, "find_area_override", lambda _editor: None)
    result, error = _ops_run.call_operator(operator, idname="object.select_all", args={"a": 1})
    assert result is None and error is not None
    assert error["code"] == 400 and "NOPE" in error["error"]


def test_property_set_refuses_python_internals(monkeypatch: pytest.MonkeyPatch) -> None:
    from blueberry.bridge.handlers import property as property_handlers

    target = types.SimpleNamespace(location=0)
    monkeypatch.setattr(
        property_handlers.resolve, "resolve_parent", lambda _path: (target, "__class__", False)
    )
    result = CommandExecutor().execute(
        "property.set", {"path": "active_object.__class__", "value": 1}
    )
    assert result["code"] == 400 and "not a Blender property" in result["error"]
    assert target.__class__ is types.SimpleNamespace


def _set_active_scene(mode: str) -> tuple[types.SimpleNamespace, list[str]]:
    """Fake bpy with a Cube (active) and a Camera; the mode_set calls are recorded."""
    calls: list[str] = []
    cube = types.SimpleNamespace(name="Cube", select_set=lambda _v: None)
    camera = types.SimpleNamespace(name="Camera", select_set=lambda _v: None)
    objects = types.SimpleNamespace(active=cube, get={"Cube": cube, "Camera": camera}.get)
    context = types.SimpleNamespace(
        mode=mode, active_object=cube, view_layer=types.SimpleNamespace(objects=objects)
    )

    def mode_set(**kwargs: object) -> set[str]:
        calls.append(str(kwargs["mode"]))
        context.mode = "OBJECT"
        return {"FINISHED"}

    bpy = types.SimpleNamespace(
        context=context,
        ops=types.SimpleNamespace(object=types.SimpleNamespace(mode_set=mode_set)),
    )
    return bpy, calls


def test_set_active_leaves_edit_mode_before_changing_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bpy, calls = _set_active_scene("EDIT_MESH")
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setattr(_shared, "find_view3d_override", lambda: None)
    result = CommandExecutor().execute("object.set_active", {"name": "Camera"})
    assert result["code"] == 200 and calls == ["OBJECT"]
    assert bpy.context.view_layer.objects.active.name == "Camera"


def test_set_active_same_object_keeps_its_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    bpy, calls = _set_active_scene("EDIT_MESH")
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setattr(_shared, "find_view3d_override", lambda: None)
    result = CommandExecutor().execute("object.set_active", {"name": "Cube"})
    assert result["code"] == 200 and calls == []


def test_brush_activate_grease_pencil_without_window_409(monkeypatch: pytest.MonkeyPatch) -> None:
    from blueberry.bridge.handlers import _ops_run

    bpy = types.SimpleNamespace(context=types.SimpleNamespace(mode="SCULPT_GREASE_PENCIL"))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setattr(_ops_run, "_has_window", lambda: False)
    result = CommandExecutor().execute(
        "brush.activate",
        {
            "mode": "SCULPT_GREASE_PENCIL",
            "asset_library_type": "ESSENTIALS",
            "relative_asset_identifier": "brushes/essentials_brushes-gp_sculpt.blend/Brush/Twist",
        },
    )
    assert result["code"] == 409 and "window" in result["error"]


def test_brush_activate_reference_of_another_json_type_400() -> None:
    result = CommandExecutor().execute(
        "brush.activate",
        {"mode": ["SCULPT"], "asset_library_type": "ESSENTIALS", "relative_asset_identifier": "x"},
    )
    assert result["code"] == 400
