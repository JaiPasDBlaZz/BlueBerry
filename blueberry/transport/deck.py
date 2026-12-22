# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""“Add to deck” : `deck_add` and `deck_slots` messages. PURE.

Never imports bpy.

- Client → server `deck_slots`: the Stream Deck plugin announces its slots
  `{type, id, slots: [{id, free, label?, page?, deck?}]}`; the server replies `result`.
  `deck` is the name of the slot's Stream Deck, sent only when several are connected.
- Server → client `deck_add`: `{type, id, slot, kind, label, icon?, payload}`; the
  plugin fills slot `slot` (or the next free one if `null`) and replies
  `{type: "result", id, status, code, result: {slot}}`.
- Server → client `profile_install`: `{type, id, file, pages}`; in the Elgato app, the plugin
  shows the pages `pages` (numbers) of the `.streamDeckProfile` `file` instead of its own, and
  replies `{type: "result", id, status, code, result: {profile, pages, used_before}}`.
- Server → client `plugin_settings`: `{type, id, set?}`; the plugin changes the settings `set`
  (`decks_off`, `pages_off`, `modes`, `editors`…) and replies with its state:
  `{type: "result", id, status, code, result: {host, decks: [{id, name, model, on}], globals}}`.

`kind` and `payload` (real bpy paths and ops, no alias):

- `operator`: `{idname, args?}` (`mesh.bevel`, the operator's args);
- `tool`: `{idname}` (`builtin.move`);
- `brush_asset`: `{asset_library_type, asset_library_identifier,
  relative_asset_identifier, name?, mode?}` (`asset_library_identifier` is empty for the
  brushes shipped with Blender, required for a library of the user);
- `material`, `object`, `node_group`: `{asset_library_type, asset_library_identifier,
  relative_asset_identifier, name?}`, used by `material.apply`, `object.add` and
  `node_group.add` (`LOCAL`: data-block of the open file, `Material/<name>`);
- `property`: `{path, value?}` (bpy path; without `value`, toggles a boolean);
- `menu`: `{idname}` (`VIEW3D_MT_add`, opened by `wm.call_menu`).
"""

from __future__ import annotations

from typing import Any

# Raw JSON value received from a client, before validation.
Json = object

MAX_SLOTS = 200
MAX_LABEL = 64

_ASSET_FIELDS = ("asset_library_type", "relative_asset_identifier")

# Required `payload` fields for each `kind`.
KINDS: dict[str, tuple[str, ...]] = {
    "operator": ("idname",),
    "tool": ("idname",),
    "brush_asset": _ASSET_FIELDS,
    "material": _ASSET_FIELDS,
    "object": _ASSET_FIELDS,
    "node_group": _ASSET_FIELDS,
    "property": ("path",),
    "menu": ("idname",),
}


def parse_slots(raw: Json) -> list[dict[str, Any]] | None:
    """Validated `slots` list of a `deck_slots`; None if invalid. PURE."""
    if not isinstance(raw, list) or len(raw) > MAX_SLOTS:
        return None
    slots: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            return None
        slot_id, free = item.get("id"), item.get("free")
        if not isinstance(slot_id, str) or not slot_id or not isinstance(free, bool):
            return None
        if slot_id in seen:
            continue
        seen.add(slot_id)
        slot: dict[str, Any] = {"id": slot_id, "free": free}
        label = item.get("label")
        if isinstance(label, str) and label:
            slot["label"] = label[:MAX_LABEL]
        page = item.get("page")
        if isinstance(page, (int, str)) and not isinstance(page, bool):
            slot["page"] = page
        deck = item.get("deck")
        if isinstance(deck, str) and deck.strip():
            slot["deck"] = deck.strip()[:MAX_LABEL]
        slots.append(slot)
    return slots


def build_item(
    kind: Json, label: Json, payload: Json, icon: Json = None
) -> tuple[dict[str, Any] | None, str | None]:
    """Validated `deck_add` content: (item, None) or (None, error). PURE."""
    if kind not in KINDS:
        return None, f"kind : {', '.join(KINDS)}"
    if not isinstance(payload, dict):
        return None, "payload: object expected"
    missing = [k for k in KINDS[kind] if not isinstance(payload.get(k), str) or not payload[k]]
    library = payload.get("asset_library_identifier", "")
    if KINDS[kind] is _ASSET_FIELDS and not isinstance(library, str):
        return None, "payload.asset_library_identifier: text expected"
    if payload.get("asset_library_type") == "CUSTOM" and not payload.get(
        "asset_library_identifier"
    ):
        missing.append("asset_library_identifier")
    if missing:
        return None, f"payload ({kind}): {', '.join(missing)} required"
    if kind == "operator" and not isinstance(payload.get("args", {}), dict):
        return None, "payload.args: object expected"
    if not isinstance(label, str) or not label.strip():
        return None, "label required"
    item: dict[str, Any] = {"kind": kind, "label": label.strip()[:MAX_LABEL], "payload": payload}
    if isinstance(icon, str) and icon:
        item["icon"] = icon
    return item, None


def pick_client(
    announced: list[tuple[Any, list[dict[str, Any]]]], slot: str | None
) -> tuple[Any, str | None]:
    """Client to send an addition to: (client, None) or (None, error). PURE.

    `announced`: (client, slots) of the clients that announced their slots, from most
    recent to oldest. A named slot goes to its client; otherwise the first
    client with a free slot.
    """
    if not announced:
        return None, "no Stream Deck plugin connected"
    if slot:
        for client, slots in announced:
            if any(s["id"] == slot for s in slots):
                return client, None
        return None, f"unknown slot: {slot}"
    for client, slots in announced:
        if any(s["free"] for s in slots):
            return client, None
    return None, "no free slot on the deck"


def all_slots(announced: list[tuple[Any, list[dict[str, Any]]]]) -> tuple[dict[str, Any], ...]:
    """Slots of all clients, for Blender's submenu. PURE."""
    return tuple(slot for _, slots in announced for slot in slots)


def slot_groups(
    slots: tuple[dict[str, Any], ...],
) -> list[tuple[str, list[tuple[str, dict[str, Any]]]]]:
    """Slots as Blender's submenu shows them: [(deck name, [(text, slot)])]. PURE.

    One group per deck when the plugin names them, otherwise a single group named "".
    Slots without content are numbered within their group.
    """
    groups: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for slot in slots:
        group = groups.setdefault(slot.get("deck", ""), [])
        text = slot.get("label") or f"Slot {len(group) + 1}"
        if "page" in slot:
            text += f" · page {slot['page']}"
        group.append((text if slot["free"] else f"{text} (replace)", slot))
    return list(groups.items())
