# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Stream Deck integration is optional: the rest of the addon must work without it."""

from __future__ import annotations

import ast
import pathlib
import types

import pytest

from blueberry.core import variant

_PACKAGE = pathlib.Path(__file__).resolve().parents[1]


def test_only_load_streamdeck_reaches_the_integration() -> None:
    """A direct import elsewhere would break the vanilla build."""
    offenders = []
    for path in _PACKAGE.rglob("*.py"):
        if path.relative_to(_PACKAGE).parts[0] in ("streamdeck", "tests"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(alias.name for alias in node.names)]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            if any("streamdeck" in name.split(".") for name in names):
                offenders.append(f"{path.relative_to(_PACKAGE)}:{node.lineno}")
    assert offenders == []


def test_load_streamdeck(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    module = variant.load_streamdeck()
    assert module is not None
    assert module.__name__ == "blueberry.streamdeck"
    monkeypatch.setattr(variant, "_ROOT", tmp_path)  # vanilla: no streamdeck/ folder
    assert variant.load_streamdeck() is None


_BLUE = "bl_ext.blender_org.blueberry"
_BANANA = "bl_ext.user_default.bananadeck"


def test_alone_or_next_to_unrelated_addons_it_runs() -> None:
    from blueberry.core.coexist import settle

    for current, full in ((_BLUE, False), (_BANANA, True)):
        verdict = settle(current, full, [current, "bl_ext.blender_org.other_addon"], {})
        assert verdict.reason is None and verdict.ask == ()


def test_blueberry_stands_down_for_bananadeck() -> None:
    from blueberry.core.coexist import settle

    verdict = settle(_BLUE, False, [_BLUE, _BANANA], {})
    assert verdict.reason is not None and "BananaDeck" in verdict.reason


def test_bananadeck_asks_a_running_blueberry_to_stand_down() -> None:
    from blueberry.core.coexist import settle

    asked: list[str] = []
    running = types.SimpleNamespace(stand_down=asked.append)
    verdict = settle(_BANANA, True, [_BLUE, _BANANA], {_BLUE: running})
    assert verdict.reason is None and verdict.ask == (asked.append,)
    # Not started yet (Blender starting): it will stand down by itself.
    assert settle(_BANANA, True, [_BLUE, _BANANA], {}) == settle(_BANANA, True, [_BANANA], {})


def test_never_fights_an_addon_too_old_to_stand_down() -> None:
    from blueberry.core.coexist import settle

    old_full = types.SimpleNamespace()  # the Stream Deck build when its id was `blueberry`
    verdict = settle(_BANANA, True, [_BLUE, _BANANA], {_BLUE: old_full})
    assert verdict.reason is not None and "too old" in verdict.reason
    for current, full in ((_BLUE, False), (_BANANA, True)):
        verdict = settle(current, full, [current, "blender_context_bridge"], {})
        assert verdict.reason is not None and "old version" in verdict.reason


def test_same_extension_from_two_repositories_runs_once() -> None:
    from blueberry.core.coexist import settle

    first, second = "bl_ext.blender_org.blueberry", "bl_ext.user_default.blueberry"
    assert settle(first, False, [first, second], {}).reason is None
    assert settle(second, False, [first, second], {}).reason is not None
