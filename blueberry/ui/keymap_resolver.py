# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolving a keyboard/mouse event -> bpy operator via keyconfigs.active.

The scan is restricted to the keymaps ACTIVE IN THE CURRENT MODE (pure table of
`core/modes.py`): without it, a key bound in several modes (e.g. F) resolved
to another mode's operator. `ui/` still imports neither `bridge/` nor
`transport/` (INV-UI-5) — `core/` is the bottom layer, open to all.

PURE (meaning: no side effects, no mutation outside the cache). Any
exception returns None (INV-UI-8). NEVER imports bpy at runtime (the
context is passed as an argument) -> testable outside Blender.
THREAD: main thread only (called from the modal, never from the draw).
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from ..context import keymap_reader
from ..core.modes import keymap_names_for_context_mode

if TYPE_CHECKING:
    import bpy

# Cache: (event_type, ctrl, shift, alt, mode) -> idname | None.
# `mode` in the key = implicit invalidation on mode change.
_cache: dict[tuple[str, bool, bool, bool, str], str | None] = {}

# REVERSE resolver cache: (idname, props_key, mode) -> shortcut label | None.
_shortcut_cache: dict[tuple[str, tuple | None, str], str | None] = {}


# Blender does not report a shortcut change in the preferences: the
# caches therefore have a short lifetime (a key press stays instant, and a changed
# shortcut is taken into account a few seconds later).
CACHE_TTL = 5.0
_cache_born = time.monotonic()


def clear_cache() -> None:
    """Clear the caches (file load, changed shortcuts)."""
    global _cache_born
    _cache.clear()
    _shortcut_cache.clear()
    _cache_born = time.monotonic()


def _expire_cache() -> None:
    if time.monotonic() - _cache_born > CACHE_TTL:
        clear_cache()


def resolve(
    event_type: str,
    ctrl: bool,
    shift: bool,
    alt: bool,
    context: bpy.types.Context,
) -> str | None:
    """Return the idname of the operator bound to this shortcut, or None.

    Uses keyconfigs.active (merged keyconfig actually applied by
    Blender: defaults + customizations). Result cached.
    """
    _expire_cache()
    mode = getattr(context, "mode", "") or ""
    key = (event_type, bool(ctrl), bool(shift), bool(alt), mode)
    if key in _cache:
        return _cache[key]
    result = _resolve_uncached(event_type, ctrl, shift, alt, context)
    _cache[key] = result
    return result


def _resolve_uncached(
    event_type: str,
    ctrl: bool,
    shift: bool,
    alt: bool,
    context: bpy.types.Context,
) -> str | None:
    try:
        for keymap in _mode_keymaps(context):
            for item in keymap.keymap_items:
                if (
                    item.type == event_type
                    and keymap_reader.modifier_matches(item, "ctrl", bool(ctrl))
                    and keymap_reader.modifier_matches(item, "shift", bool(shift))
                    and keymap_reader.modifier_matches(item, "alt", bool(alt))
                    and item.active
                ):
                    return item.idname
        return None
    except Exception:  # noqa: BLE001 - INV-UI-8: any exception -> None
        return None


def _mode_keymaps(context: bpy.types.Context) -> list:
    """Keymaps of the current mode (+ generic ones), from most specific to most general."""
    mode = getattr(context, "mode", "") or ""
    return keymap_reader.iter_keymaps(context, keymap_names_for_context_mode(mode))


# --- REVERSE resolver: idname -> shortcut label ------------------------------


def resolve_shortcut(
    idname: str,
    context: bpy.types.Context,
    props: dict[str, object] | None = None,
) -> str | None:
    """Return the label of the shortcut bound to `idname` (e.g. "G", "Shift+A"), or None.

    `props` (optional) disambiguates multi-purpose operators (e.g. `wm.call_menu`
    with `name`, `object.mode_set` with `mode`): an item whose properties
    match is preferred; otherwise we fall back to the first item with the same idname.
    THREAD: main. Never raises (INV-UI-8).
    """
    _expire_cache()
    mode = getattr(context, "mode", "") or ""
    pkey = tuple(sorted((k, repr(v)) for k, v in props.items())) if props else None
    key = (idname, pkey, mode)
    if key in _shortcut_cache:
        return _shortcut_cache[key]
    result = _resolve_shortcut_uncached(idname, context, props)
    _shortcut_cache[key] = result
    return result


def _resolve_shortcut_uncached(
    idname: str, context: bpy.types.Context, props: dict[str, object] | None
) -> str | None:
    try:
        fallback: str | None = None
        for keymap in _mode_keymaps(context):
            for item in keymap.keymap_items:
                if item.idname != idname or not item.active:
                    continue
                label = keymap_reader.format_shortcut(item)
                if label is None:
                    continue
                if props and _props_match(item, props):
                    return label  # exact match (idname + properties)
                if fallback is None:
                    fallback = label
        return fallback
    except Exception:  # noqa: BLE001 - INV-UI-8
        return None


def _props_match(item: object, props: dict[str, object]) -> bool:
    """True if ALL the `props` properties match those of the item."""
    item_props = getattr(item, "properties", None)
    if item_props is None:
        return False
    for k, v in props.items():
        try:
            if not hasattr(item_props, k) or getattr(item_props, k) != v:
                return False
        except Exception:  # noqa: BLE001 - exotic comparison -> no match
            return False
    return True
