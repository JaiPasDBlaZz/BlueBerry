# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""keymap_resolver tests (with a fake context — no bpy at runtime)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from blueberry.core.modes import keymap_names_for_context_mode
from blueberry.ui import keymap_resolver


@dataclass
class FakeKMI:
    type: str
    idname: str
    ctrl: bool = False
    shift: bool = False
    alt: bool = False
    oskey: bool = False
    active: bool = True
    properties: object | None = None


class FakeProps:
    """Mimics item.properties: arbitrary attributes reachable via getattr."""

    def __init__(self, **kw: object) -> None:
        self.__dict__.update(kw)


@dataclass
class FakeKeymap:
    keymap_items: list[FakeKMI]
    name: str = "Object Mode"  # keymaps filtered by name (see core/modes.py)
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
    mode: str = "OBJECT"
    window_manager: FakeWM | None = None


def _ctx(
    items: list[FakeKMI], mode: str = "OBJECT", keymap: str | None = None
) -> FakeContext:
    """Fake context whose single keymap carries, by default, the mode's name."""
    name = keymap or keymap_names_for_context_mode(mode)[0]
    return FakeContext(
        mode=mode,
        window_manager=FakeWM(
            FakeKeyconfigs(FakeKeyconfig([FakeKeymap(items, name=name)]))
        ),
    )


def setup_function() -> None:
    keymap_resolver.clear_cache()


def test_resolves_matching_binding() -> None:
    ctx = _ctx([FakeKMI(type="Z", idname="ed.undo", ctrl=True)])
    assert keymap_resolver.resolve("Z", True, False, False, ctx) == "ed.undo"


def test_no_match_returns_none() -> None:
    ctx = _ctx([FakeKMI(type="Z", idname="ed.undo", ctrl=True)])
    assert keymap_resolver.resolve("Z", False, False, False, ctx) is None


def test_inactive_item_ignored() -> None:
    ctx = _ctx([FakeKMI(type="G", idname="transform.translate", active=False)])
    assert keymap_resolver.resolve("G", False, False, False, ctx) is None


def test_first_match_wins() -> None:
    ctx = _ctx(
        [
            FakeKMI(type="A", idname="first.op"),
            FakeKMI(type="A", idname="second.op"),
        ]
    )
    assert keymap_resolver.resolve("A", False, False, False, ctx) == "first.op"


def test_exception_returns_none() -> None:
    # window_manager None -> AttributeError caught -> None (INV-UI-8).
    assert keymap_resolver.resolve("A", False, False, False, FakeContext()) is None


def test_keymap_of_another_mode_ignored() -> None:
    # In Grease Pencil, a binding from the Sculpt keymap must not be resolved.
    ctx = _ctx(
        [FakeKMI(type="F", idname="wm.radial_control")],
        mode="PAINT_GREASE_PENCIL",
        keymap="Sculpt",
    )
    assert keymap_resolver.resolve("F", False, False, False, ctx) is None


def test_grease_pencil_keymap_resolved() -> None:
    ctx = _ctx(
        [FakeKMI(type="B", idname="grease_pencil.erase_box")],
        mode="PAINT_GREASE_PENCIL",
    )
    assert (
        keymap_resolver.resolve("B", False, False, False, ctx)
        == "grease_pencil.erase_box"
    )


def test_cache_keyed_by_mode() -> None:
    ctx = _ctx([FakeKMI(type="TAB", idname="object.mode_set")], mode="OBJECT")
    assert keymap_resolver.resolve("TAB", False, False, False, ctx) == "object.mode_set"
    # Cache hit (same key) returns the stored value.
    assert keymap_resolver.resolve("TAB", False, False, False, ctx) == "object.mode_set"


# --- Reverse resolver: idname -> shortcut ----------------------------------


def test_resolve_shortcut_basic() -> None:
    ctx = _ctx([FakeKMI(type="G", idname="transform.translate")])
    assert keymap_resolver.resolve_shortcut("transform.translate", ctx) == "G"


def test_resolve_shortcut_with_modifiers() -> None:
    ctx = _ctx([FakeKMI(type="A", idname="wm.call_menu", shift=True)])
    assert keymap_resolver.resolve_shortcut("wm.call_menu", ctx) == "Shift+A"


def test_resolve_shortcut_tab_label() -> None:
    ctx = _ctx([FakeKMI(type="TAB", idname="object.editmode_toggle")])
    assert keymap_resolver.resolve_shortcut("object.editmode_toggle", ctx) == "Tab"


def test_resolve_shortcut_no_match_returns_none() -> None:
    ctx = _ctx([FakeKMI(type="G", idname="transform.translate")])
    assert keymap_resolver.resolve_shortcut("object.delete", ctx) is None


def test_resolve_shortcut_inactive_ignored() -> None:
    ctx = _ctx([FakeKMI(type="X", idname="object.delete", active=False)])
    assert keymap_resolver.resolve_shortcut("object.delete", ctx) is None


def test_resolve_shortcut_props_disambiguate() -> None:
    # Two wm.call_menu: we must pick the one whose properties.name matches.
    ctx = _ctx(
        [
            FakeKMI(type="A", idname="wm.call_menu", shift=True,
                    properties=FakeProps(name="VIEW3D_MT_add")),
            FakeKMI(type="W", idname="wm.call_menu",
                    properties=FakeProps(name="VIEW3D_MT_object_context_menu")),
        ]
    )
    assert keymap_resolver.resolve_shortcut(
        "wm.call_menu", ctx, {"name": "VIEW3D_MT_object_context_menu"}
    ) == "W"


def test_resolve_shortcut_props_fallback_first() -> None:
    # Props matching nothing -> fallback to the first item with the same idname.
    ctx = _ctx([FakeKMI(type="G", idname="transform.translate",
                        properties=FakeProps(orient_type="GLOBAL"))])
    assert keymap_resolver.resolve_shortcut(
        "transform.translate", ctx, {"constraint_axis": [True, False, False]}
    ) == "G"


def test_caches_expire_after_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    """#9: a shortcut changed in the preferences is eventually re-read."""
    from blueberry.ui import keymap_resolver as kr

    kr.clear_cache()
    kr._cache[("A", False, False, False, "OBJECT")] = "old.op"
    kr._expire_cache()
    assert kr._cache  # still fresh
    monkeypatch.setattr(kr, "_cache_born", kr._cache_born - kr.CACHE_TTL - 1)
    kr._expire_cache()
    assert not kr._cache
