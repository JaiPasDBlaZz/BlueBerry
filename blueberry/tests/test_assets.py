# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""material.apply, object.add, node_group.add: references and refusals (fake bpy)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from blueberry.bridge.commands import CommandExecutor
from blueberry.bridge.handlers import _assets as assets

OPS = ("material.apply", "object.add", "node_group.add")


def test_split_reference() -> None:
    split = assets.split_reference
    assert split("sub/a.blend/Material/Red/2", "Material") == ("sub/a.blend", "Red/2")
    assert split("Material/Red", "Material") == ("", "Red")
    assert split("a.blend/Object/Red", "Material") is None
    assert split("a.blend/Material/", "Material") is None
    assert split("Material/", "Material") is None


@pytest.mark.parametrize("op", OPS)
def test_reference_required(op: str) -> None:
    for params in ({}, {"asset_library_type": "LOCAL"},
                   {"asset_library_type": "LOCAL", "relative_asset_identifier": 3}):
        assert CommandExecutor().execute(op, params)["code"] == 400


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    blocks = {"Red": "own red"}
    data = NS(filepath="", materials=NS(
        get=lambda key: None if isinstance(key, tuple) else blocks.get(key)))
    monkeypatch.setitem(sys.modules, "bpy", NS(data=data))
    monkeypatch.setattr(assets, "_asset_roots", lambda: ("", {"Mine": str(tmp_path)}))
    return tmp_path


def test_local_datablock(library: Path) -> None:
    assert assets.asset_datablock("LOCAL", "", "Material/Red", "Material") == ("own red", True)
    with pytest.raises(assets.AssetNotFoundError, match="'Blue' not found"):
        assets.asset_datablock("LOCAL", "", "Material/Blue", "Material")


def test_open_library_file_is_not_appended_to_itself(library: Path) -> None:
    (library / "a.blend").touch()
    sys.modules["bpy"].data.filepath = str(library / "a.blend")
    found = assets.asset_datablock("CUSTOM", "Mine", "a.blend/Material/Red", "Material")
    assert found == ("own red", True)


@pytest.mark.parametrize(("lib_type", "lib_id", "rel", "message"), [
    ("ALL", "", "a.blend/Material/Red", "unsupported asset library"),
    ("CUSTOM", "Other", "a.blend/Material/Red", "asset library not found"),
    ("CUSTOM", "Mine", "a.blend/Material/Red", "file not found"),
    ("CUSTOM", "Mine", "../a.blend/Material/Red", "file not found"),
    ("CUSTOM", "Mine", "Material/Red", "file not found"),
    ("CUSTOM", "Mine", "a.blend/Object/Red", "not a Material reference"),
])
def test_broken_references(
    library: Path, lib_type: str, lib_id: str, rel: str, message: str
) -> None:
    with pytest.raises(assets.AssetNotFoundError, match=message):
        assets.asset_datablock(lib_type, lib_id, rel, "Material")
