# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure tests: data path syntax (core.paths) and JSON conversion (core.values)."""

from __future__ import annotations

import math

import pytest

from blueberry.core import paths, values


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("mode", ("context", "mode")),
        ("bpy.context.scene.frame_current", ("context", "scene.frame_current")),
        ("  bpy.data.objects['Cube'].location ", ("data", "objects['Cube'].location")),
        ("bcb.brush_size", ("context", "bcb.brush_size")),
    ],
)
def test_split_root(raw: str, expected: tuple[str, str]) -> None:
    assert paths.split_root(raw) == expected


def test_head_and_needs_area() -> None:
    assert paths.head("space_data.shading.type") == "space_data"
    assert paths.head("selected_objects[0].name") == "selected_objects"
    assert paths.needs_area("space_data.shading.type")
    assert paths.needs_area("bpy.context.region_data.view_perspective")
    assert not paths.needs_area("scene.frame_current")
    assert not paths.needs_area("bpy.data.screens['Layout'].areas")


@pytest.mark.parametrize(
    ("path", "parent", "last", "subscript"),
    [
        ("mode", "", "mode", False),
        ("a.b.c", "a.b", "c", False),
        ("object.location[0]", "object.location", 0, True),
        ('objects["Cube"]', "objects", "Cube", True),
        ("modifiers['a.b[0]'].levels", "modifiers['a.b[0]']", "levels", False),
        ('modifiers["x"]["y"]', 'modifiers["x"]', "y", True),
    ],
)
def test_split_last(path: str, parent: str, last: object, subscript: bool) -> None:
    assert paths.split_last(path) == (parent, last)
    assert paths.is_subscript(path) is subscript


@pytest.mark.parametrize(
    "bad", ["", "a.", "a.1b", "a[0", "a]", "a['x]", "a[foo]", "a[True]", "a[1.5]", "a[0]b"]
)
def test_split_last_rejects_malformed(bad: str) -> None:
    with pytest.raises(ValueError):
        paths.split_last(bad)


class _Rna:
    def __init__(self, identifier: str) -> None:
        self.identifier = identifier


class _FakeId:
    """Mimics a bpy ID: `rna_type`/`bl_rna`, `name`, no `__len__`."""

    rna_type = object()

    def __init__(self, name: str) -> None:
        self.name = name
        self.bl_rna = _Rna("Object")

    def __repr__(self) -> str:
        return f"bpy.data.objects['{self.name}']"


def test_to_json_scalars_and_sets() -> None:
    assert values.to_json(None) is None
    assert values.to_json(True) is True
    assert values.to_json(3) == 3
    assert values.to_json("x") == "x"
    assert values.to_json(1.5) == 1.5
    assert values.to_json(math.nan) is None
    assert values.to_json(math.inf) is None
    assert values.to_json({"VERT", "EDGE"}) == ["EDGE", "VERT"]


def test_to_json_sequences_and_structs() -> None:
    assert values.to_json((1.0, 2.0, 3.0)) == [1.0, 2.0, 3.0]
    assert values.to_json([[1, 0], [0, 1]]) == [[1, 0], [0, 1]]
    assert values.to_json({"a": (1, 2)}) == {"a": [1, 2]}
    assert values.to_json(_FakeId("Cube")) == {
        "type": "Object",
        "name": "Cube",
        "path": "bpy.data.objects['Cube']",
    }
    assert values.to_json([_FakeId("A")])[0]["name"] == "A"


def test_to_json_caps_size_and_depth_and_never_raises() -> None:
    assert len(values.to_json(range(values.MAX_ITEMS + 50))) == values.MAX_ITEMS
    deep: list = []
    node = deep
    for _ in range(20):
        node.append([])
        node = node[0]
    out = values.to_json(deep)
    depth = 0
    while isinstance(out, list) and out:
        out, depth = out[0], depth + 1
    assert depth <= 6

    class Broken:
        def __iter__(self):  # noqa: ANN204
            raise RuntimeError("deleted ID")

    assert values.to_json(Broken()) is None
    assert values.to_json(object()).startswith("<object")


class _Tool:
    idname = "builtin.brush"

    def path_resolve(self, rest: str) -> object:
        return getattr(self, rest)


class _Tools:
    def __init__(self) -> None:
        self.calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def from_space_view3d_mode(self, *args: object, **kwargs: object) -> _Tool:
        self.calls.append((args, kwargs))
        return _Tool()


class _Context:
    def __init__(self) -> None:
        self.mode = "SCULPT"
        self.tools = _Tools()

    def path_resolve(self, rest: str) -> object:
        return {"mode": self.mode, "workspace.tools": self.tools}[rest]


def test_read_only_call_resolves_like_python_and_never_creates() -> None:
    from types import SimpleNamespace

    from blueberry.context import resolve

    context = _Context()
    bpy = SimpleNamespace(context=context, data=None)
    path = "bpy.context.workspace.tools.from_space_view3d_mode(bpy.context.mode).idname"
    assert resolve._resolve_here(bpy, path) == "builtin.brush"
    assert context.tools.calls == [(("SCULPT",), {"create": False})]
    with pytest.raises(resolve.PathError):
        resolve._resolve_here(bpy, "workspace.tools.from_space_view3d_mode('SCULPT', create=True)")
    assert context.tools.calls[-1][1] == {"create": False}
    for forbidden in (
        "scene.frame_set(1)",
        "workspace.tools.from_space_view3d_mode(__import__('os'))",
    ):
        with pytest.raises(resolve.PathError):
            resolve._resolve_here(bpy, forbidden)


@pytest.mark.parametrize(
    ("path", "index"),
    [
        ('objects["Cube (1)"].location', -1),
        ('objects["a\\"(b"].name', -1),
        ("path_resolve('a(b')", 12),
        ('objects["Cube (1)"].path_resolve("name")', 32),
    ],
)
def test_call_start_ignores_quoted_parentheses(path: str, index: int) -> None:
    assert paths.call_start(path) == index


def test_resolve_key_with_parentheses(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    from blueberry.context import resolve

    bpy = types.ModuleType("bpy")
    bpy.data = types.SimpleNamespace(path_resolve=lambda p: p)  # type: ignore[attr-defined]
    bpy.context = types.SimpleNamespace()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    rest = 'objects["Cube (1)"].name'
    assert resolve.resolve(f"bpy.data.{rest}") == rest, "left to bpy, not parsed as a call"
