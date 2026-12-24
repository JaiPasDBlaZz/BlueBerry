# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""The integration of another add-on is optional: the bridge works without it, and alone."""

from __future__ import annotations

import ast
import pathlib
import sys
import types

import pytest

import blueberry
from blueberry.core import integration

_PACKAGE = pathlib.Path(__file__).resolve().parents[1]


def test_only_load_integration_reaches_the_integration() -> None:
    """A direct import elsewhere would break the bridge alone."""
    offenders = []
    for path in _PACKAGE.rglob("*.py"):
        if path.relative_to(_PACKAGE).parts[0] in (integration.NAME, "tests"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(alias.name for alias in node.names)]
                # `from .core.integration import …` names the module that loads it.
                if (node.module or "").endswith(f"core.{integration.NAME}"):
                    continue
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            if any(integration.NAME in name.split(".") for name in names):
                offenders.append(f"{path.relative_to(_PACKAGE)}:{node.lineno}")
    assert offenders == []


def test_the_bridge_alone_has_no_integration() -> None:
    assert not (_PACKAGE / integration.NAME).exists()
    assert integration.load_integration() is None


def test_an_integration_next_to_the_bridge_is_loaded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    folder = tmp_path / integration.NAME
    folder.mkdir()
    (folder / "__init__.py").write_text("from ..core import config\nMARK = 1\n", encoding="utf-8")
    monkeypatch.setattr(blueberry, "__path__", [*blueberry.__path__, str(tmp_path)])
    name = f"blueberry.{integration.NAME}"
    try:
        module = integration.load_integration()
        assert module is not None and module.__name__ == name and module.MARK == 1
        assert module.config is sys.modules["blueberry.core.config"]
    finally:
        sys.modules.pop(name, None)
        vars(blueberry).pop(integration.NAME, None)


def test_a_broken_integration_stays_visible(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    folder = tmp_path / integration.NAME
    folder.mkdir()
    (folder / "__init__.py").write_text("import nothing_named_like_this\n", encoding="utf-8")
    monkeypatch.setattr(blueberry, "__path__", [*blueberry.__path__, str(tmp_path)])
    with pytest.raises(ImportError):
        integration.load_integration()
    sys.modules.pop(f"blueberry.{integration.NAME}", None)


# What an add-on built on the bridge may use: docs/ARCHITECTURE.md, “Integration”. Removing
# or renaming one breaks that add-on, whose code is in another repository.
_KEPT_STABLE = {
    "blueberry": ("server", "restart_server", "stood_down_reason"),
    "blueberry.transport.server": ("WebSocketTransport",),
    "blueberry.core.logging": ("get_logger",),
    "blueberry.core.modes": (
        "BRUSH_MODE_FLAGS", "CONTEXT_TO_MODE_SET", "paint_attr_for_context_mode",
    ),
    "blueberry.core.values": ("to_json",),
    "blueberry.core.coexist": ("addon_id", "NAMES"),
    "blueberry.context.brush_reader": (
        "asset_roots", "brush_previews", "preview_key", "encode_preview",
    ),
}


def test_what_an_integration_uses_is_still_there() -> None:
    import importlib

    for module, names in _KEPT_STABLE.items():
        loaded = importlib.import_module(module)
        missing = [name for name in names if not hasattr(loaded, name)]
        assert missing == [], f"{module}: {missing}"
    from blueberry.transport.server import WebSocketTransport

    for name in ("handle", "request", "is_active"):
        assert hasattr(WebSocketTransport, name)
    # preferences.py imports bpy: its names are read in the source.
    source = (_PACKAGE / "preferences.py").read_text(encoding="utf-8")
    for name in ("class BridgeAddonPreferences", "def draw_stood_down", "def draw_settings"):
        assert name in source


def test_the_bridge_holds_no_update_code() -> None:
    """extensions.blender.org refuses an add-on that handles its updates or adds a repository."""
    for path in _PACKAGE.rglob("*.py"):
        if path.relative_to(_PACKAGE).parts[0] == "tests":
            continue
        text = path.read_text(encoding="utf-8")
        assert "releases/latest" not in text, path
        assert "extensions.repos" not in text, path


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

    old_full = types.SimpleNamespace()  # an add-on built on the bridge when its id was `blueberry`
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
