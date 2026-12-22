# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading Blender keymaps. The ONLY keymaps -> bpy door.

Exposes the current context's `bpy.types.KeyMapItem`s (structure and field names
ISO Blender) for two uses:
- `query.keymap` : catalog of the mode's shortcuts, each item replayable;
- `keymap.run`   : resolving a shortcut -> item to run.

The keyconfig read is `keyconfigs.active`: the MERGED keymap actually applied by
Blender (defaults + user customizations).

PURE (no side effects) and no module-level `import bpy` — the context is
passed as an argument, so testable outside Blender with fakes.
THREAD: main thread only.
Robust: every exception is swallowed (empty list / None), never propagated.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..core.keys import os_key_label
from ..core.logging import get_logger
from ..core.values import to_json

if TYPE_CHECKING:
    import bpy

log = get_logger(__name__)

# Display labels for a few event types (the rest is shown raw, e.g. "G").
_KEY_LABELS = {"TAB": "Tab", "SPACE": "Space", "RET": "Enter", "ESC": "Esc"}

# KeyMapItem fields describing the key combination (ISO bpy names).
_EVENT_FIELDS = ("type", "value", "key_modifier")
_MODIFIER_FIELDS = ("ctrl", "shift", "alt", "oskey")


def modifier_state(item: object, name: str) -> bool | None:
    """State a KeyMapItem asks of a modifier: True (held), False (released), None (any).

    Blender stores `ctrl`, `shift`, `alt` and `oskey` as integers: 1, 0, and -1 for “any
    state” (an item with `any` set has them all at -1).
    """
    value = getattr(item, name, False)
    if isinstance(value, bool):
        return value
    try:
        number = int(value)
    except (TypeError, ValueError):
        return bool(value)
    return None if number < 0 else number > 0


def modifier_matches(item: object, name: str, held: bool) -> bool:
    """True if the item accepts this modifier being `held` (or not)."""
    state = modifier_state(item, name)
    return state is None or state == held


def format_shortcut(item: object) -> str | None:
    """Format a keymap_item as a label, e.g. 'Shift+A', 'Alt+Z', 'G'. None if empty."""
    event_type = getattr(item, "type", "") or ""
    if event_type in ("", "NONE"):
        return None
    parts: list[str] = []
    if modifier_state(item, "ctrl"):
        parts.append("Ctrl")
    if modifier_state(item, "shift"):
        parts.append("Shift")
    if modifier_state(item, "alt"):
        parts.append("Alt")
    if modifier_state(item, "oskey"):
        parts.append(os_key_label())
    parts.append(_KEY_LABELS.get(event_type, event_type))
    return "+".join(parts)


def iter_keymaps(context: bpy.types.Context, names: tuple[str, ...]) -> list[Any]:
    """Keymaps of `keyconfigs.active` carrying one of `names`, IN THE ORDER of `names`.

    The order of the names carries the priority (from most specific to most generic): it
    is what breaks ties between two keymaps binding the same key. Names missing from the
    current keyconfig are ignored (cross-version robustness), modal keymaps are dropped.
    """
    try:
        keyconfig = context.window_manager.keyconfigs.active
        if keyconfig is None:
            return []
        by_name: dict[str, Any] = {}
        for keymap in keyconfig.keymaps:
            name = getattr(keymap, "name", "")
            if name in by_name or getattr(keymap, "is_modal", False):
                continue
            by_name[name] = keymap
        return [by_name[name] for name in names if name in by_name]
    except Exception:  # noqa: BLE001 - reader: never raises
        return []


def read_properties(item: object) -> dict[str, Any]:
    """Properties ACTUALLY set by the keymap on the operator (call kwargs).

    `is_property_set` tells what the shortcut fixes apart from the operator's defaults:
    so we only return what Blender would actually pass. NEVER raises.
    """
    return _set_properties(getattr(item, "properties", None))


def _set_properties(props: Any) -> dict[str, Any]:
    """A macro holds the properties of its operators (`TRANSFORM_OT_translate`…): nested dict."""
    out: dict[str, Any] = {}
    try:
        if props is None:
            return out
        for ident in props.bl_rna.properties.keys():
            if ident == "rna_type":
                continue
            try:
                if not props.is_property_set(ident):
                    continue
                value = getattr(props, ident)
                if hasattr(value, "is_property_set"):
                    if nested := _set_properties(value):
                        out[ident] = nested
                else:
                    out[ident] = to_json(value)
            except Exception:  # noqa: BLE001 - exotic property: ignored
                continue
    except Exception:  # noqa: BLE001
        return out
    return out


def read_item(item: object) -> dict[str, Any]:
    """Describe a KeyMapItem: ISO bpy fields + derived `shortcut` and `properties`."""
    entry: dict[str, Any] = {
        "idname": str(getattr(item, "idname", "") or ""),
        # Readable operator name (translated by Blender), e.g. “Add Node”: it is the
        # label the Stream Deck inspector shows in the shortcut list.
        "name": str(getattr(item, "name", "") or ""),
        "map_type": str(getattr(item, "map_type", "") or ""),
        "active": bool(getattr(item, "active", True)),
        "is_user_modified": bool(getattr(item, "is_user_modified", False)),
        "repeat": bool(getattr(item, "repeat", False)),
        "id": int(getattr(item, "id", 0) or 0),
    }
    for field in _EVENT_FIELDS:
        entry[field] = str(getattr(item, field, None) or "")
    # Booleans: true only when the shortcut needs the modifier held. `any` tells that
    # the item fires whatever the modifiers are.
    for field in _MODIFIER_FIELDS:
        entry[field] = modifier_state(item, field) is True
    entry["any"] = all(modifier_state(item, field) is None for field in _MODIFIER_FIELDS)
    entry["shortcut"] = format_shortcut(item)
    entry["properties"] = read_properties(item)
    return entry


def read_keymaps(
    context: bpy.types.Context, names: tuple[str, ...]
) -> list[dict[str, Any]]:
    """Describe the `names` keymaps and their items (priority order kept).

    Each keymap: name, space_type, region_type, keymap_items (see `read_item`).
    """
    result: list[dict[str, Any]] = []
    for keymap in iter_keymaps(context, names):
        try:
            items = [read_item(item) for item in keymap.keymap_items]
        except Exception:  # noqa: BLE001
            items = []
        result.append(
            {
                "name": str(getattr(keymap, "name", "") or ""),
                "space_type": str(getattr(keymap, "space_type", "") or ""),
                "region_type": str(getattr(keymap, "region_type", "") or ""),
                "keymap_items": items,
            }
        )
    return result


def find_item(
    context: bpy.types.Context,
    names: tuple[str, ...],
    *,
    type: str,  # noqa: A002 - ISO bpy name (KeyMapItem.type)
    value: str = "PRESS",
    ctrl: bool = False,
    shift: bool = False,
    alt: bool = False,
    oskey: bool = False,
    key_modifier: str = "NONE",
) -> tuple[str, object] | None:
    """First ACTIVE item binding this combination, keymaps walked in order.

    Returns (keymap name, item) or None. Reproduces the PER-MODE priority, not
    all of Blender's event dispatch (active tool, region under the mouse,
    running modal): it is a “best effort” resolution, enough to replay a
    mode shortcut from the network.
    """
    for keymap in iter_keymaps(context, names):
        try:
            for item in keymap.keymap_items:
                if not getattr(item, "active", True):
                    continue
                if str(getattr(item, "type", "")) != type:
                    continue
                if str(getattr(item, "value", "")) != value:
                    continue
                if not modifier_matches(item, "ctrl", ctrl):
                    continue
                if not modifier_matches(item, "shift", shift):
                    continue
                if not modifier_matches(item, "alt", alt):
                    continue
                if not modifier_matches(item, "oskey", oskey):
                    continue
                if str(getattr(item, "key_modifier", "NONE")) != key_modifier:
                    continue
                return str(getattr(keymap, "name", "") or ""), item
        except Exception:  # noqa: BLE001 - unreadable keymap: move on to the next
            continue
    return None
