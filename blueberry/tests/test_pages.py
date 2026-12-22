# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""New pages connected to modes and editors (streamdeck/pages.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from blueberry.streamdeck import opendeck, pages
from blueberry.streamdeck.profiles import ProfileError

PD = "jaipasdblazz.banana-deck.sdPlugin"


def _key(index: int, what: str) -> dict[str, Any]:
    return {"context": f"Keypad.{index}.0", "action": {"uuid": "x.mode"}, "settings": {"is": what}}


def _config(tmp_path: Path, settings: dict[str, Any] | None = None) -> Path:
    """Two decks with pages 0 and 2: slot 0 is common, slot 1 is not. A third one has none."""
    config = tmp_path / "opendeck"
    for device, size in (("sd-A", 32), ("sd-B", 8)):
        for number, name in ((0, "Object"), (2, "Sculpt")):
            keys: list[Any] = [_key(0, "toggle"), _key(1, name), *[None] * (size - 2)]
            path = config / "profiles" / device / "Blender" / f"{number} {name}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"keys": keys, "sliders": [], "infobars": []}))
            icon = config / "images" / device / "Blender" / path.stem / "Keypad.1.0" / "0-user.png"
            icon.parent.mkdir(parents=True)
            icon.write_bytes(name.encode())
    (config / "profiles" / "sd-C").mkdir()
    if settings is not None:
        (config / "settings").mkdir()
        (config / "settings" / f"{PD}.json").write_text(json.dumps(settings))
    return config


def _keys(config: Path, device: str, name: str) -> list[Any]:
    file = config / "profiles" / device / "Blender" / f"{name}.json"
    return [k and k["settings"]["is"] for k in json.loads(file.read_text())["keys"]]


def test_page_is_created_on_every_deck_and_connected(tmp_path: Path) -> None:
    config = _config(tmp_path, {"bridge": "ws://pc", "editors": {"UV": None}})
    devices = pages.decks_with_pages(config, PD, ["sd-A", "sd-B", "sd-C"])
    assert devices == ("sd-A", "sd-B")
    done = pages.create_page(config, PD, devices, "My/sculpt", ["SCULPT"], ["ShaderNodeTree"])
    assert done == pages.Created(41, ("sd-A", "sd-B"), True), "0 to 40 belong to the plugin"
    assert _keys(config, "sd-A", "41 My sculpt") == ["toggle", *[None] * 31]
    assert _keys(config, "sd-B", "41 My sculpt") == ["toggle", *[None] * 7]
    assert opendeck.read_settings(config, PD) == {
        "bridge": "ws://pc",
        "modes": {"SCULPT": 41},
        "editors": {"UV": None, "ShaderNodeTree": 41},
    }
    again = pages.create_page(config, PD, devices, "Other", [], [], pages.EMPTY)
    assert again.number == 42
    assert _keys(config, "sd-A", "42 Other") == [None] * 32


def test_copy_of_the_page_connected_today(tmp_path: Path) -> None:
    config = _config(tmp_path, {"modes": {"POSE": 2}})
    pages.create_page(config, PD, ["sd-A"], "Pose", ["POSE"], [], pages.COPY)
    assert _keys(config, "sd-A", "41 Pose")[:3] == ["toggle", "Sculpt", None]
    icon = config / "images" / "sd-A" / "Blender" / "41 Pose" / "Keypad.1.0" / "0-user.png"
    assert icon.read_bytes() == b"Sculpt"


def test_decks_left_alone_keep_their_pages(tmp_path: Path) -> None:
    config = _config(tmp_path, {"decks_off": ["sd-A"], "follow": False})
    assert pages.decks_with_pages(config, PD, ["sd-A", "sd-B"]) == ("sd-B",)
    assert not pages.create_page(config, PD, ["sd-B"], "P", ["EDIT"], []).follows


def test_nothing_is_created_without_a_name_or_a_deck(tmp_path: Path) -> None:
    config = _config(tmp_path)
    with pytest.raises(ProfileError, match="name"):
        pages.create_page(config, PD, ["sd-A"], " / ", ["EDIT"], [])
    with pytest.raises(ProfileError, match="Install everything"):
        pages.create_page(config, PD, [], "P", ["EDIT"], [])
    assert not (config / "settings").exists()


def test_a_failure_leaves_no_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path)

    def full(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(opendeck, "update_settings", full)
    with pytest.raises(OSError, match="disk full"):
        pages.create_page(config, PD, ["sd-A"], "P", ["EDIT"], [])
    assert len(list((config / "profiles" / "sd-A" / "Blender").iterdir())) == 2


def test_a_name_designates_a_mode_or_an_editor() -> None:
    assert pages.MODES[pages.named(pages.MODES, " sculpt ") or 0][0] == "SCULPT"
    assert pages.named(pages.EDITORS, "Sculpt") is None
    assert pages.named(pages.MODES, "My page") is None
    # The page of the Sculpt mask tools is a row of the modes, with a page of its own.
    mask = pages.MODES[pages.named(pages.MODES, "Sculpt: Mask Tools") or 0]
    assert (mask[0], mask[2]) == ("SCULPT/MASK", 40)


def test_tables_have_one_page_each() -> None:
    table = (*pages.MODES, *pages.EDITORS)
    assert sorted(page for _, _, page in table) == list(range(pages.FIRST_FREE))
