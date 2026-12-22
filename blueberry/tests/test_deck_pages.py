# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Choice of the Blender pages of each Stream Deck (streamdeck/deck_pages.py). No bpy, no host."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from blueberry.streamdeck import deck_pages as dp
from blueberry.streamdeck import opendeck, pages
from blueberry.streamdeck.installer import plan as p
from blueberry.streamdeck.profiles import ProfileError

PD = p.PLUGIN_DIR
BUNDLED = {0: "0 Object", 1: "1 Edit", 2: "2 Sculpt", 13: "13 Geometry Nodes"}


def _config(tmp_path: Path, devices: dict[str, tuple[int, int]]) -> Path:
    """An OpenDeck folder with the plugin and, for each device, a page of its size."""
    config = tmp_path / "opendeck"
    source = config / "plugins" / PD / "profiles" / "opendeck" / "Blender"
    source.mkdir(parents=True)
    for name in BUNDLED.values():
        (source / f"{name}.json").write_text(json.dumps({"keys": [None] * 32, "sliders": []}))
    for device, (keys, sliders) in devices.items():
        folder = config / "profiles" / device
        folder.mkdir(parents=True)
        (folder / "Default.json").write_text(
            json.dumps({"keys": [None] * keys, "sliders": [None] * sliders})
        )
    return config


def _pages(config: Path, device: str) -> list[str]:
    return sorted(f.stem for f in (config / "profiles" / device / "Blender").glob("*.json"))


def test_default_pages_are_those_of_the_plugin() -> None:
    rows = dp.default_pages()
    assert [n for n, _, _ in rows] == list(range(pages.FIRST_FREE))
    assert rows[2] == (2, "Sculpt", dp.MODE)
    assert rows[13] == (13, "Geometry Nodes", dp.EDITOR)
    assert rows[40] == (40, "Sculpt: Mask Tools", dp.MODE)


def test_unreadable_pages_off_is_left_out() -> None:
    raw = {"sd-A": [5, 2, 2, "x", -1, True], "sd-B": [], "sd-C": "all", 3: [1]}
    assert dp.parse_pages_off(raw) == {"sd-A": (2, 5)}
    assert dp.parse_pages_off(None) == {}


def test_opendeck_decks_show_what_is_there_and_what_is_wanted(tmp_path: Path) -> None:
    config = _config(tmp_path, {"sd-A": (32, 0), "sd-B": (8, 4)})
    blender = config / "profiles" / "sd-A" / "Blender"
    blender.mkdir()
    for name in ("0 Object", "2 Sculpt", "41 Mine"):
        (blender / f"{name}.json").write_text("{}")
    opendeck.update_settings(
        config, PD, {"decks_off": ["sd-B"], "pages_off": {"sd-A": [1, 2]}, "modes": {"POSE": 41}}
    )
    first, second = dp.opendeck_decks(
        config, PD, ("sd-A", "sd-B"), {"sd-A": "XL", "sd-B": "Plus"}
    )
    assert (first.label, first.on, second.on) == ("Stream Deck XL (sd-A)", True, False)
    by_number = {page.number: page for page in first.pages}
    assert len(by_number) == pages.FIRST_FREE + 1
    assert (by_number[0].wanted, by_number[0].present) == (True, True)
    assert (by_number[1].wanted, by_number[1].present) == (False, False)
    assert (by_number[2].wanted, by_number[2].present) == (False, True)
    assert (by_number[41].name, by_number[41].kind) == ("Mine", dp.CUSTOM)
    assert by_number[41].shown_for == ("Pose",)
    assert by_number[3].shown_for == (), "Pose shows page 41 now"
    assert by_number[21].shown_for == ("Dope Sheet",)
    assert dp.choice_of([first, second]) == dp.Choice(("sd-B",), {"sd-A": (1, 2)})


def test_choice_kept_by_the_addon_is_used_until_the_plugin_has_one(tmp_path: Path) -> None:
    config = _config(tmp_path, {"sd-A": (32, 0)})
    kept = dp.Choice(("sd-A",), {"sd-A": (4,)})
    (deck,) = dp.opendeck_decks(config, PD, ("sd-A",), {"sd-A": "XL"}, kept)
    assert not deck.on and [p.number for p in deck.pages if not p.wanted] == [4]
    opendeck.update_settings(config, PD, {"decks_off": [], "pages_off": {}})
    (deck,) = dp.opendeck_decks(config, PD, ("sd-A",), {"sd-A": "XL"}, kept)
    assert deck.on and len(deck.wanted) == pages.FIRST_FREE


def test_only_the_chosen_pages_are_copied(tmp_path: Path) -> None:
    config = _config(tmp_path, {"sd-A": (32, 0), "sd-B": (8, 4), "sd-C": (32, 0)})
    models = {"sd-A": "XL", "sd-B": "Plus", "sd-C": "XL"}
    choice = dp.Choice(("sd-C",), {"sd-A": (1, 13), "sd-B": (0,)})
    done = dp.apply_opendeck(config, PD, choice, tuple(models), models, running=True)
    assert _pages(config, "sd-A") == ["0 Object", "2 Sculpt"]
    assert not (config / "profiles" / "sd-B" / "Blender").exists(), "the plugin adapts them"
    assert not (config / "profiles" / "sd-C" / "Blender").exists(), "left alone"
    assert (dict(done.copied), dict(done.moved), done.backup) == ({"sd-A": 2}, {}, None)
    saved = opendeck.read_settings(config, PD)
    assert saved == {"decks_off": ["sd-C"], "pages_off": {"sd-A": [1, 13], "sd-B": [0]}}
    assert opendeck.read_pages_off(config, PD) == {"sd-A": (1, 13), "sd-B": (0,)}


def test_a_page_put_back_is_copied_and_nothing_is_overwritten(tmp_path: Path) -> None:
    config = _config(tmp_path, {"sd-A": (32, 0)})
    models = {"sd-A": "XL"}
    dp.apply_opendeck(config, PD, dp.Choice((), {"sd-A": (1,)}), ("sd-A",), models, True)
    mine = config / "profiles" / "sd-A" / "Blender" / "0 Object.json"
    mine.write_text('{"keys": ["mine"]}')
    done = dp.apply_opendeck(config, PD, dp.Choice(), ("sd-A",), models, True)
    assert dict(done.copied) == {"sd-A": 1}
    assert _pages(config, "sd-A") == ["0 Object", "1 Edit", "13 Geometry Nodes", "2 Sculpt"]
    assert mine.read_text() == '{"keys": ["mine"]}'
    assert opendeck.read_settings(config, PD)["pages_off"] == {}


def test_pages_taken_away_wait_for_opendeck_to_quit(tmp_path: Path) -> None:
    config = _config(tmp_path, {"sd-A": (32, 0)})
    models = {"sd-A": "XL"}
    dp.apply_opendeck(config, PD, dp.Choice(), ("sd-A",), models, True)
    icons = config / "images" / "sd-A" / "Blender" / "2 Sculpt" / "Keypad.0.0"
    icons.mkdir(parents=True)
    (icons / "0-user.png").write_bytes(b"png")
    choice = dp.Choice((), {"sd-A": (2, 13)})

    running = dp.apply_opendeck(config, PD, choice, ("sd-A",), models, running=True)
    assert (dict(running.kept), running.backup) == ({"sd-A": 2}, None)
    assert "2 Sculpt" in _pages(config, "sd-A"), "OpenDeck holds it in memory"

    stopped = dp.apply_opendeck(config, PD, choice, ("sd-A",), models, running=False)
    assert dict(stopped.moved) == {"sd-A": 2} and not stopped.kept
    assert _pages(config, "sd-A") == ["0 Object", "1 Edit"]
    assert stopped.backup is not None
    moved = stopped.backup / "profiles" / "sd-A" / "Blender"
    assert sorted(f.stem for f in moved.glob("*.json")) == ["13 Geometry Nodes", "2 Sculpt"]
    kept_icon = stopped.backup / "images" / "sd-A" / "Blender" / "2 Sculpt" / "Keypad.0.0"
    assert (kept_icon / "0-user.png").read_bytes() == b"png"


def test_decks_of_the_running_plugin() -> None:
    state = {
        "host": "elgato",
        "decks": [
            {"id": "AAAAAAAA1111", "name": "Stream Deck XL", "model": "XL", "on": True},
            {"id": "BBBBBBBB2222", "name": "Stream Deck XL", "model": "XL", "on": False},
            {"id": "CCCC", "name": "", "model": None, "on": True},
            {"name": "no id"},
        ],
        "globals": {
            "pages_off": {"AAAAAAAA1111": [2, 3]},
            "modes": [
                {"mode": "OBJECT", "page": 0, "default": 0},
                {"mode": "SCULPT", "page": None, "default": 2},
                {"mode": "POSE", "page": 0, "default": 3},
            ],
            "editors": [{"editor": "OUTLINER", "label": "Outliner", "page": 29, "default": 29}],
        },
    }
    first, second, third = dp.plugin_decks(state)
    assert first.label == "Stream Deck XL (AAAAAAAA)" and second.label.endswith("(BBBBBBBB)")
    assert third.label == "CCCC" and not second.on
    assert [page.number for page in first.pages if not page.wanted] == [2, 3]
    assert all(page.present for page in first.pages)
    assert first.pages[0].shown_for == ("Object", "Pose")
    assert first.pages[2].shown_for == (), "Sculpt shows no page"
    stored = dp.tables_to_settings(state["globals"])
    assert stored["modes"] == {"OBJECT": 0, "SCULPT": None, "POSE": 0}
    assert dp.follows_editors(stored), "by default"
    modes_only = dp.tables_to_settings({"follow": True, "follow_editors": False, "modes": []})
    assert modes_only == {"follow": True, "follow_editors": False, "modes": {}}
    assert not dp.follows_editors(modes_only)


def test_one_page_added_or_taken_away() -> None:
    choice = dp.Choice(("sd-B",), {"sd-A": (2,)})
    less = dp.with_page(choice, "sd-A", 5, False)
    assert less == dp.Choice(("sd-B",), {"sd-A": (2, 5)})
    assert dp.with_page(less, "sd-A", 2, True).pages_off == {"sd-A": (5,)}
    assert dp.with_page(choice, "sd-A", 2, True).pages_off == {}
    assert dp.with_page(choice, "sd-C", 1, False).settings() == {
        "decks_off": ["sd-B"], "pages_off": {"sd-A": [2], "sd-C": [1]},
    }


def test_page_connected_to_exactly_the_chosen_modes() -> None:
    settings = {"modes": {"POSE": 2}, "editors": {"OUTLINER": 2, "UV": None}, "follow": False}
    assert dp.connected_keys(settings, 2) == ({"SCULPT", "POSE"}, {"OUTLINER"})
    changed = dp.connect_page(settings, 2, ["EDIT"], ["UV"])
    assert set(changed) == {"modes", "editors"}
    # Sculpt showed its own page and shows none now; Pose and the Outliner go back to theirs.
    assert changed["modes"] == {"SCULPT": None, "EDIT": 2}
    assert changed["editors"] == {"UV": 2}
    assert dp.connected_keys(changed, 2) == ({"EDIT"}, {"UV"})
    assert dp.connected_keys(changed, 3) == ({"POSE"}, set())


def test_answer_of_the_plugin_or_a_line_for_the_user() -> None:
    assert dp.check_reply({"status": "ok", "result": {"decks": []}}) == {"decks": []}
    for code, word in ((503, "not connected"), (504, "Install everything"), (500, "boom")):
        with pytest.raises(ProfileError, match=word):
            dp.check_reply({"status": "error", "code": code, "error": "boom"})
