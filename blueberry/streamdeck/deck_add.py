# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""“Add to deck” on the Blender side: send operator and slots submenu.

The `bcb.deck_add` operator sends a content (`kind`, `label`, JSON `payload`) to the
connected Stream Deck plugin; the plugin puts it on the chosen slot or the next free one.
`draw_targets` draws the targets (“Next free”, then each slot announced
by `deck_slots`) for a content: it is the submenu that the “Add to
deck” entries (right click, Asset Shelf…) show.
"""

from __future__ import annotations

import json
from typing import Any

import bpy

from ..core.logging import get_logger
from ..transport import deck
from .deck_capture import (
    editor_menus,
    explain,
    from_asset,
    from_brush,
    menu_children,
    menu_choices,
)

log = get_logger(__name__)

_KINDS = [
    ("operator", "Operator", "bpy operator (idname + args)"),
    ("tool", "Tool", "Toolbar tool (builtin.*)"),
    ("brush_asset", "Brush", "Brush from the asset library"),
    ("material", "Material", "Material applied to the active object"),
    ("object", "Object", "Object added to the scene"),
    ("node_group", "Node Group", "Node group added as a modifier or a node"),
    ("property", "Property", "bpy property (toggle or value)"),
    ("menu", "Menu", "Menu opened by wm.call_menu"),
]

# Content of the `BCB_MT_deck_add` submenu (set by `open_menu`).
_pending: dict[str, Any] | None = None


def plugin_transport() -> Any:  # noqa: ANN401 - WebSocketTransport or None
    from .. import _transport as transport

    return transport


class BCB_OT_deck_add(bpy.types.Operator):
    bl_idname = "bcb.deck_add"
    bl_label = "Add to deck"
    bl_description = "Put this action on a Slot key of the Stream Deck"
    bl_options = {"INTERNAL"}

    kind: bpy.props.EnumProperty(items=_KINDS, name="Type")  # type: ignore[valid-type]
    label: bpy.props.StringProperty(name="Label")  # type: ignore[valid-type]
    icon: bpy.props.StringProperty(name="Icon")  # type: ignore[valid-type]
    payload: bpy.props.StringProperty(name="Content (JSON)", default="{}")  # type: ignore[valid-type]
    slot: bpy.props.StringProperty(name="Slot", description="Empty: the next free one")  # type: ignore[valid-type]

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            payload = json.loads(self.payload or "{}")
        except ValueError:
            self.report({"ERROR"}, "Add to deck: unreadable JSON content")
            return {"CANCELLED"}
        if self.kind == "brush_asset" and isinstance(payload, dict) and "preview" not in payload:
            preview = _brush_preview(context, payload)
            if preview:
                payload["preview"] = preview
        item, problem = deck.build_item(self.kind, self.label, payload, self.icon or None)
        if item is None:
            self.report({"ERROR"}, f"Add to deck: {problem}")
            return {"CANCELLED"}
        transport = plugin_transport()
        if transport is None or not transport.is_active:
            self.report({"ERROR"}, "Add to deck: the BananaDeck bridge is stopped")
            return {"CANCELLED"}
        result = transport.deck_add(item, self.slot or None)
        if result.get("status") != "ok":
            self.report({"ERROR"}, f"Add to deck: {result.get('error', 'refused')}")
            return {"CANCELLED"}
        where = (result.get("result") or {}).get("slot") or self.slot
        suffix = f" ({where})" if where else ""
        self.report({"INFO"}, f"“{item['label']}” added to the deck{suffix}")
        return {"FINISHED"}


def _brush_preview(context: bpy.types.Context, payload: dict[str, Any]) -> str | None:
    """Preview (PNG data URL) of the brush to add: the active brush's if it is
    that one (right click in the Asset Shelf), otherwise read from its library."""
    from ..context import brush_reader
    from ..core.modes import paint_attr_for_context_mode

    relative = payload.get("relative_asset_identifier")
    try:
        brush = from_brush(context)
        if brush is not None and brush["payload"]["relative_asset_identifier"] == relative:
            attr = paint_attr_for_context_mode(context.mode) or ""
            active = getattr(getattr(context.tool_settings, attr, None), "brush", None)
            url = brush_reader._encode_preview(getattr(active, "preview", None))
            if url:
                return url
        key = brush_reader.preview_key(
            str(payload.get("asset_library_type", "")),
            str(payload.get("asset_library_identifier", "")),
            str(relative),
        )
        return brush_reader.brush_previews().get("previews", {}).get(key)
    except Exception:  # noqa: BLE001 - without a preview, the key keeps its icon
        log.debug("brush preview not found", exc_info=True)
        return None


def draw_targets(layout: bpy.types.UILayout, item: dict[str, Any]) -> None:
    """Targets of an addition: next free, then the slots announced by the plugin."""
    transport = plugin_transport()
    slots = transport.deck_slots if transport is not None else ()
    if not slots:
        layout.label(text="No Stream Deck plugin connected", icon="ERROR")
        return

    def entry(text: str, slot: str, icon: str) -> None:
        op = layout.operator(BCB_OT_deck_add.bl_idname, text=text, icon=icon)
        op.kind = item["kind"]
        op.label = item["label"]
        op.icon = item.get("icon", "")
        op.payload = json.dumps(item.get("payload", {}))
        op.slot = slot

    free = [s for s in slots if s["free"]]
    if free:
        entry("Next free", "", "ADD")
    else:
        layout.label(text="No free slot", icon="INFO")
    for name, group in deck.slot_groups(slots):
        layout.separator()
        if name:
            layout.label(text=name)
        for text, slot in group:
            entry(text, slot["id"], "RADIOBUT_OFF" if slot["free"] else "RADIOBUT_ON")


class BCB_MT_deck_add(bpy.types.Menu):
    bl_idname = "BCB_MT_deck_add"
    bl_label = "Add to deck"

    def draw(self, _context: bpy.types.Context) -> None:
        if _pending is None:
            self.layout.label(text="Nothing to add", icon="INFO")
            return
        draw_targets(self.layout, _pending)


def open_menu(item: dict[str, Any]) -> None:
    """Open the slots submenu for `item` (content validated by build_item)."""
    global _pending
    _pending = item
    bpy.ops.wm.call_menu(name=BCB_MT_deck_add.bl_idname)


# Keeps the strings of the enum items alive (bpy requirement for dynamic items).
_menu_items: list[tuple[str, str, str]] = []


def _menu_enum(_self: Any, context: bpy.types.Context) -> list[tuple[str, str, str]]:
    global _menu_items
    menus = []
    for name in dir(bpy.types):
        if "_MT_" not in name:
            continue
        cls = getattr(bpy.types, name, None)
        menus.append((name, str(getattr(cls, "bl_label", "") or "")))
    area = getattr(getattr(context, "area", None), "type", "") if context else ""
    _menu_items = [(i, text, "") for i, text in menu_choices(menus, area)]
    return _menu_items


class BCB_OT_deck_add_menu(bpy.types.Operator):
    """Pick a menu to put on the deck (Blender does not tell which menu was clicked)"""

    bl_idname = "bcb.deck_add_menu"
    bl_label = "Add a menu to the deck"
    bl_options = {"INTERNAL"}
    bl_property = "menu"

    menu: bpy.props.EnumProperty(items=_menu_enum, name="Menu")  # type: ignore[valid-type]

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        if self.properties.is_property_set("menu"):
            return self.execute(context)
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, _context: bpy.types.Context) -> set[str]:
        idname = self.menu
        cls = getattr(bpy.types, idname, None)
        label = str(getattr(cls, "bl_label", "") or idname)
        item, problem = deck.build_item("menu", label, {"idname": idname})
        if item is None:
            self.report({"ERROR"}, f"Add to deck: {problem}")
            return {"CANCELLED"}
        open_menu(item)
        return {"FINISHED"}


def _menu_label(idname: str) -> str:
    return str(getattr(getattr(bpy.types, idname, None), "bl_label", "") or idname)


def _children(idname: str, context: bpy.types.Context) -> list[str]:
    return menu_children(lambda name: getattr(bpy.types, name, None), idname, context)


class BCB_MT_deck_menus(bpy.types.Menu):
    """Editor header menus and their submenus, to put on the deck.

    The menu to expand arrives through `context.bcb_menu` (`context_string_set`); without it,
    the root is the editor's header menu (`VIEW3D_MT_editor_menus`…), which follows
    the mode (Object, Edit…).
    """

    bl_idname = "BCB_MT_deck_menus"
    bl_label = "Editor menus"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        parent = getattr(context, "bcb_menu", None)
        if not parent:
            parent = editor_menus(getattr(getattr(context, "area", None), "type", "") or "")
        else:
            add = layout.operator(BCB_OT_deck_add_menu.bl_idname,
                                  text=f"Add “{_menu_label(parent)}”", icon="ADD")
            add.menu = parent
            layout.separator()
        children = _children(parent, context) if parent else []
        if not children and not getattr(context, "bcb_menu", None):
            layout.label(text="No header menus here", icon="INFO")
            return
        for child in children:
            if _children(child, context):
                row = layout.row()
                row.context_string_set("bcb_menu", child)
                row.menu(BCB_MT_deck_menus.bl_idname, text=_menu_label(child))
            else:
                op = layout.operator(BCB_OT_deck_add_menu.bl_idname, text=_menu_label(child))
                op.menu = child


def draw_button_context(menu: bpy.types.Menu, context: bpy.types.Context) -> None:
    """“Add to deck” entry of the buttons' right-click menu (like favorites)."""
    global _pending
    try:
        item, reason = explain(context)
    except Exception:  # noqa: BLE001 - the context menu must never break
        log.warning("add to deck: button not captured", exc_info=True)
        item, reason = None, "error, see the bridge log"
    if item is None and reason is None:
        # Menu button (“Add”, “Lattice ▸”): Blender does not tell which one.
        menu.layout.separator()
        menu.layout.menu(BCB_MT_deck_menus.bl_idname, text="Add a menu to the deck", icon="ADD")
        menu.layout.operator(BCB_OT_deck_add_menu.bl_idname, text="Search for a menu…",
                             icon="VIEWZOOM")
        return
    if item is None:
        if reason:
            # Say why rather than showing nothing.
            log.info("add to deck unavailable: %s", reason)
            menu.layout.separator()
            menu.layout.label(text=f"Add to deck: {reason}", icon="INFO")
        return
    built, _problem = deck.build_item(item["kind"], item["label"], item["payload"])
    if built is None:
        return
    _pending = built
    menu.layout.separator()
    menu.layout.menu(BCB_MT_deck_add.bl_idname, icon="ADD")


def draw_brush_context(menu: bpy.types.Menu, context: bpy.types.Context) -> None:
    """“Add to deck” entry of the right click on an Asset Shelf brush.

    The brush shelf menu (`VIEW3D_MT_brush_context_menu`) acts on the active
    brush: the right click activated it before opening the menu.
    """
    try:
        item = from_brush(context)
    except Exception:  # noqa: BLE001 - the context menu must never break
        log.debug("add to deck: brush not captured", exc_info=True)
        return
    _draw_entry(menu, item)


def draw_asset_context(menu: bpy.types.Menu, context: bpy.types.Context) -> None:
    """“Add to deck” entry of the Asset Browser's right click, for the active asset."""
    from ..context.brush_reader import _asset_roots

    try:
        item = from_asset(getattr(context, "asset", None), *_asset_roots())
    except Exception:  # noqa: BLE001 - the context menu must never break
        log.debug("add to deck: asset not captured", exc_info=True)
        return
    _draw_entry(menu, item)


def _draw_entry(menu: bpy.types.Menu, item: dict[str, Any] | None) -> None:
    """“Add to deck ▸” for `item`; nothing if there is nothing to add."""
    global _pending
    if item is None:
        return
    built, _problem = deck.build_item(item["kind"], item["label"], item["payload"])
    if built is None:
        return
    _pending = built
    menu.layout.separator()
    menu.layout.menu(BCB_MT_deck_add.bl_idname, icon="ADD")


# (Blender menu, draw function)
_HOOKS = (
    ("UI_MT_button_context_menu", draw_button_context),
    ("VIEW3D_MT_brush_context_menu", draw_brush_context),
    ("ASSETBROWSER_MT_context_menu", draw_asset_context),
)


def register_menu() -> None:
    for name, draw in _HOOKS:
        menu = getattr(bpy.types, name, None)
        if menu is not None:
            menu.append(draw)


def unregister_menu() -> None:
    for name, draw in _HOOKS:
        menu = getattr(bpy.types, name, None)
        if menu is not None:
            try:
                menu.remove(draw)
            except ValueError:
                pass


CLASSES = (BCB_OT_deck_add, BCB_MT_deck_add, BCB_OT_deck_add_menu, BCB_MT_deck_menus)
