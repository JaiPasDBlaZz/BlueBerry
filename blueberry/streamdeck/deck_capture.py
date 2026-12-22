# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""“Add to deck” on right click: from the clicked button to the `deck_add` content. PURE.

Duck typing on the button context menu context (`button_operator`,
`button_pointer`, `button_prop`), never imports bpy. Cases covered:

- toolbar tool (`wm.tool_set_by_id`) → `tool`;
- `wm.call_menu` / `wm.call_menu_pie` → `menu`;
- any other operator button → `operator` (idname + set properties);
- property (checkbox, enum, number…) → `property`: bpy path relative to the
  context (`space_data.…`, `active_object.…`, `scene.…`) or in `bpy.data[…]`; a
  checkbox becomes a toggle, any other value is taken as is;
- material, object or node group (its name, or a field that links to it) → `material`,
  `object`, `node_group`.

An asset of the Asset Browser goes through `from_asset`.

A menu button (“Add”, “Lattice ▸”) gives nothing to Python: Blender only sets
`button_operator`, `button_pointer` and `button_prop` in the context. For those, we
offer to pick the menu in a search (`menu_choices`), the editor's menus first.
"""

from __future__ import annotations

import os
import re
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..core.modes import BRUSH_MODE_FLAGS, CONTEXT_TO_MODE_SET, paint_attr_for_context_mode
from ..core.values import to_json

_MENU_OPS = {"wm.call_menu", "wm.call_menu_pie"}
# Buttons of the Add menus for a node group asset.
_NODE_GROUP_OPS = {"node.add_group_asset", "object.modifier_add_node_group"}
_SKIP_PROPS = {"rna_type"}


def op_idname(identifier: str) -> str:
    """`MESH_OT_bevel` → `mesh.bevel` (already dotted: unchanged). PURE."""
    if "_OT_" in identifier:
        module, name = identifier.split("_OT_", 1)
        return f"{module.lower()}.{name}"
    return identifier


def _readable(name: str) -> str:
    """`builtin_brush.Draw` → `Draw`, `builtin.select_box` → `Select box`."""
    tail = name.rsplit(".", 1)[-1].replace("_", " ").strip()
    return tail[:1].upper() + tail[1:] if tail else name


def operator_args(op: Any) -> dict[str, Any]:  # noqa: ANN401 - OperatorProperties
    """Set properties of an operator button, as JSON. PURE."""
    args: dict[str, Any] = {}
    for prop in getattr(getattr(op, "bl_rna", None), "properties", ()):
        name = getattr(prop, "identifier", "")
        if not name or name in _SKIP_PROPS:
            continue
        try:
            if not op.is_property_set(name):
                continue
            value = to_json(getattr(op, name))
        except (AttributeError, TypeError, RuntimeError):
            continue
        if value is not None and not isinstance(value, dict):
            args[name] = value
    return args


def portable_identifier(relative: str, sep: str = os.sep) -> str:
    """`relative_asset_identifier` with `/`, whatever the system. PURE.

    Blender builds it with the separator of the system (`\\` on Windows) and reads both;
    the bridge and the plugin only know `/` (preview keys, names, `.blend/<Folder>/`).
    """
    return relative.replace("\\", "/") if sep == "\\" else relative


def _brush_from_args(args: dict[str, Any], context: Any) -> dict[str, Any] | None:
    """`brush.asset_activate` (button of an Asset Shelf brush) → `brush_asset`."""
    relative = args.get("relative_asset_identifier")
    if not isinstance(relative, str) or not relative:
        return None
    relative = portable_identifier(relative)
    name = relative.rsplit("/", 1)[-1]
    context_mode = getattr(context, "mode", "") or ""
    return {
        "kind": "brush_asset",
        "label": name,
        "payload": {
            "asset_library_type": str(args.get("asset_library_type") or "ESSENTIALS"),
            "asset_library_identifier": str(args.get("asset_library_identifier") or ""),
            "relative_asset_identifier": relative,
            "name": name,
            "mode": CONTEXT_TO_MODE_SET.get(context_mode, context_mode),
        },
    }


def _node_group_from_args(args: dict[str, Any]) -> dict[str, Any] | None:
    """Node group asset of an Add menu → `node_group`; None if it is not a library asset."""
    lib_type, relative = args.get("asset_library_type"), args.get("relative_asset_identifier")
    if lib_type not in ("ESSENTIALS", "CUSTOM") or not isinstance(relative, str):
        return None
    relative = portable_identifier(relative)
    _file, found, name = relative.partition(".blend/NodeTree/")
    if not found or not name:
        return None
    library = str(args.get("asset_library_identifier") or "")
    return _asset_item("node_group", name, lib_type, library, relative)


def _asset_item(
    kind: str, name: str, lib_type: str, library: str, relative: str
) -> dict[str, Any]:
    return {
        "kind": kind,
        "label": name,
        "payload": {
            "asset_library_type": lib_type,
            "asset_library_identifier": library,
            "relative_asset_identifier": relative,
            "name": name,
        },
    }


def from_operator(op: Any, context: Any = None) -> dict[str, Any] | None:
    """`deck_add` content of an operator button; None if unusable. PURE."""
    rna = getattr(op, "bl_rna", None)
    identifier = getattr(rna, "identifier", "") or ""
    if not identifier:
        return None
    idname = op_idname(identifier)
    args = operator_args(op)
    if idname == "brush.asset_activate":
        brush = _brush_from_args(args, context)
        if brush is not None:
            return brush
    if idname in _NODE_GROUP_OPS:
        group = _node_group_from_args(args)
        if group is not None:
            return group
    if idname == "wm.tool_set_by_id" and isinstance(args.get("name"), str):
        tool = args["name"]
        return {"kind": "tool", "label": _readable(tool), "payload": {"idname": tool}}
    if idname in _MENU_OPS and isinstance(args.get("name"), str):
        menu = args["name"]
        label = re.sub(r"^[A-Z0-9]+_MT_", "", menu).replace("_", " ").strip().capitalize()
        return {"kind": "menu", "label": label or menu, "payload": {"idname": menu}}
    label = getattr(rna, "name", "") or _readable(idname)
    return {"kind": "operator", "label": label, "payload": {"idname": idname, "args": args}}


def property_path(context: Any, pointer: Any, identifier: str) -> str | None:
    """bpy path (relative to `bpy.context` or in `bpy.data`) of a property. PURE."""
    # Usual context members, from most specific to broadest.
    for member in ("space_data", "tool_settings", "active_object", "scene", "view_layer",
                   "workspace", "preferences"):
        owner = getattr(context, member, None)
        if owner is None:
            continue
        if owner == pointer:
            return f"{member}.{identifier}"
        id_data = getattr(owner, "id_data", None)
        if id_data is None or id_data != getattr(pointer, "id_data", None):
            continue
        try:
            inner = pointer.path_from_id(identifier)
            # An ID has no path from itself (Blender raises an error).
            base = "" if owner == id_data else owner.path_from_id()
        except (AttributeError, TypeError, ValueError, RuntimeError):
            continue
        if not base:
            return f"{member}.{inner}"
        if inner.startswith(base + "."):
            return f"{member}.{inner[len(base) + 1:]}"
    # Mode's active brush (radius, strength… in the tool header): linked from a
    # library, its bpy.data name changes; we go through the paint settings.
    attr = paint_attr_for_context_mode(getattr(context, "mode", "") or "")
    if attr and getattr(getattr(getattr(context, "tool_settings", None), attr, None),
                        "brush", None) == pointer:
        return f"tool_settings.{attr}.brush.{identifier}"
    # Preferences: no ID, we look for the sub-structure (view, edit, inputs…).
    prefs = getattr(context, "preferences", None)
    if prefs is not None and getattr(pointer, "id_data", None) is None:
        for sub in getattr(getattr(prefs, "bl_rna", None), "properties", ()):
            name = getattr(sub, "identifier", "")
            if name and name != "rna_type" and getattr(prefs, name, None) == pointer:
                return f"preferences.{name}.{identifier}"
        return None
    try:
        inner = pointer.path_from_id(identifier)
        root = repr(pointer.id_data)
    except (AttributeError, TypeError, ValueError, RuntimeError):
        return None
    if not root.startswith("bpy.data."):
        return None
    return f"{root}.{inner}"


def from_property(context: Any, pointer: Any, prop: Any) -> dict[str, Any] | None:
    """`deck_add` content of a clicked property; None if its path cannot be found."""
    identifier = getattr(prop, "identifier", "")
    if not identifier or getattr(prop, "is_readonly", False):
        return None
    path = property_path(context, pointer, identifier)
    if path is None:
        return None
    label = getattr(prop, "name", "") or _readable(identifier)
    payload: dict[str, Any] = {"path": path}
    if getattr(prop, "type", "") != "BOOLEAN" or getattr(prop, "is_array", False):
        try:
            payload["value"] = to_json(getattr(pointer, identifier))
        except (AttributeError, TypeError):
            return None
    return {"kind": "property", "label": label, "payload": payload}


def explain(context: Any) -> tuple[dict[str, Any] | None, str | None]:
    """(content, None) for the button under the right click, otherwise (None, readable reason).

    Reason None: no button at all (nothing to show). PURE.
    """
    op = getattr(context, "button_operator", None)
    if op is not None:
        item = from_operator(op, context)
        if item is not None:
            return item, None
    pointer = getattr(context, "button_pointer", None)
    prop = getattr(context, "button_prop", None)
    if pointer is None or prop is None:
        return None, None
    item = _from_datablock_button(pointer, prop)
    if item is not None:
        return item, None
    if getattr(prop, "is_readonly", False):
        return None, "read-only value"
    if getattr(prop, "type", "") in ("POINTER", "COLLECTION"):
        return None, "list or link to a data-block, not a value"
    item = from_property(context, pointer, prop)
    if item is None:
        kind = getattr(getattr(pointer, "bl_rna", None), "identifier", "") or type(pointer).__name__
        return None, f"path not found ({kind}.{getattr(prop, 'identifier', '?')})"
    return item, None


def from_brush(context: Any) -> dict[str, Any] | None:
    """Active brush (the one a right click in the Asset Shelf just activated). PURE.

    `brush_asset_reference` of the current mode's paint settings gives the reference
    expected by `brush.asset_activate` (essentials or user library).
    """
    context_mode = getattr(context, "mode", "") or ""
    attr = paint_attr_for_context_mode(context_mode)
    settings = getattr(getattr(context, "tool_settings", None), attr, None) if attr else None
    ref = getattr(settings, "brush_asset_reference", None)
    relative = portable_identifier(getattr(ref, "relative_asset_identifier", "") or "")
    if not relative:
        return None
    brush = getattr(settings, "brush", None)
    name = getattr(brush, "name", "") or relative.rsplit("/", 1)[-1]
    return {
        "kind": "brush_asset",
        "label": name,
        "payload": {
            "asset_library_type": getattr(ref, "asset_library_type", "") or "",
            "asset_library_identifier": getattr(ref, "asset_library_identifier", "") or "",
            "relative_asset_identifier": relative,
            "name": name,
            "mode": CONTEXT_TO_MODE_SET.get(context_mode, context_mode),
        },
    }


# `AssetRepresentation.id_type` → (`kind`, folder in `relative_asset_identifier`).
_ASSET_KINDS = {
    "MATERIAL": ("material", "Material"),
    "OBJECT": ("object", "Object"),
    "NODETREE": ("node_group", "NodeTree"),
    "BRUSH": ("brush_asset", "Brush"),
}
# Asset metadata of a node group: `type` (DNA tree type), and for Geometry Nodes the traits.
_TREE_SHADER, _TREE_COMPOSITOR, _TREE_TEXTURE, _TREE_GEOMETRY = range(4)
_TRAIT_TOOL, _TRAIT_MODIFIER = 1, 64
_GROUP_TREES = {"ShaderNodeTree", "CompositorNodeTree", "TextureNodeTree", "GeometryNodeTree"}


def _from_datablock_button(pointer: Any, prop: Any) -> dict[str, Any] | None:
    """Content for the name of a data-block, or for a field that links to one. PURE."""
    identifier = getattr(prop, "identifier", "")
    if identifier == "name":
        return from_datablock(pointer)
    if getattr(prop, "type", "") == "POINTER":
        return from_datablock(getattr(pointer, identifier, None))
    return None


def from_datablock(block: Any) -> dict[str, Any] | None:
    """Content of a material, object or node group of the open file; None otherwise. PURE."""
    rna = getattr(getattr(block, "bl_rna", None), "identifier", "")
    if rna in _GROUP_TREES:
        if getattr(block, "is_embedded_data", False) or (
            getattr(block, "is_tool", False) and not getattr(block, "is_modifier", False)
        ):
            return None
        kind, folder = "node_group", "NodeTree"
    elif rna in ("Material", "Object"):
        kind, folder = rna.lower(), rna
    else:
        return None
    return _asset_item(kind, block.name, "LOCAL", "", f"{folder}/{block.name}")


def from_asset(asset: Any, essentials: str, roots: dict[str, str]) -> dict[str, Any] | None:
    """Content of an Asset Browser asset; None if Blender has nothing to do with it. PURE.

    `essentials`: folder of the assets shipped with Blender; `roots`: folder of each user
    library. Left out: the other asset types, online assets (not on the disk), and node
    tools, which Blender only runs from the menus of their mode.
    """
    kind, folder = _ASSET_KINDS.get(getattr(asset, "id_type", ""), ("", ""))
    if not kind or getattr(asset, "is_online", False):
        return None
    metadata, local = asset.metadata, asset.local_id
    if local is not None and kind != "brush_asset":
        return from_datablock(local)
    if kind == "node_group" and not _usable_group(metadata):
        return None
    if local is not None:
        lib_type, library, relative = "LOCAL", "", f"{folder}/{asset.name}"
    else:
        owner = asset.owner_asset_library
        lib_type = getattr(owner, "type", "")
        library = owner.user_library.name if lib_type == "CUSTOM" else ""
        root = {"ESSENTIALS": essentials, "CUSTOM": roots.get(library, "")}.get(lib_type, "")
        file = _relative_file(root, asset.full_library_path)
        if file is None:
            return None
        relative = f"{file}/{folder}/{asset.name}"
    item = _asset_item(kind, asset.name, lib_type, library, relative)
    if kind == "brush_asset":
        mode = next((m for m, flag in BRUSH_MODE_FLAGS if metadata.get(flag)), None)
        if mode is None:
            return None
        item["payload"]["mode"] = mode
    return item


def _usable_group(metadata: Any) -> bool:  # noqa: ANN401 - AssetMetaData
    tree = metadata.get("type")
    if tree == _TREE_GEOMETRY:
        traits = metadata.get("geometry_node_asset_traits_flag", 0)
        return bool(traits & _TRAIT_MODIFIER) or not traits & _TRAIT_TOOL
    return tree in (_TREE_SHADER, _TREE_COMPOSITOR, _TREE_TEXTURE)


def _relative_file(root: str, path: str) -> str | None:
    """`path` relative to the library folder, with `/`; None if it is outside. PURE."""
    if not root or not path:
        return None
    file, folder = Path(os.path.normpath(path)), Path(os.path.normpath(root))
    return file.relative_to(folder).as_posix() if file.is_relative_to(folder) else None


# Editor type (`area.type`) → prefix of its menus.
_SPACE_PREFIX = {
    "VIEW_3D": "VIEW3D", "NODE_EDITOR": "NODE", "IMAGE_EDITOR": "IMAGE",
    "SEQUENCE_EDITOR": "SEQUENCER", "CLIP_EDITOR": "CLIP", "DOPESHEET_EDITOR": "DOPESHEET",
    "GRAPH_EDITOR": "GRAPH", "NLA_EDITOR": "NLA", "TEXT_EDITOR": "TEXT",
    "OUTLINER": "OUTLINER", "PROPERTIES": "PROPERTIES", "FILE_BROWSER": "FILEBROWSER",
    "SPREADSHEET": "SPREADSHEET", "CONSOLE": "CONSOLE", "INFO": "INFO",
    "TOPBAR": "TOPBAR",
}


def menu_choices(menus: list[tuple[str, str]], area_type: str = "") -> list[tuple[str, str]]:
    """Menus (idname, label) offered in the search: the editor's first. PURE.

    Drops menus without a label and the addon's own; label shown as
    “Label (IDNAME)” to tell homonyms apart.
    """
    prefix = _SPACE_PREFIX.get(area_type, "")
    kept = [(i, lab) for i, lab in menus if lab and "_MT_" in i and not i.startswith("BCB_")]

    def rank(entry: tuple[str, str]) -> tuple[int, str, str]:
        own = bool(prefix) and entry[0].startswith(prefix + "_MT_")
        return (0 if own else 1, entry[1].lower(), entry[0])

    return [(i, f"{lab} ({i})") for i, lab in sorted(kept, key=rank)]


class _Recorder:
    """Fake `UILayout`: records the submenus a menu `draw` asks for, ignores the rest."""

    def __init__(self, found: list[str], inline: Callable[[str], None]) -> None:
        object.__setattr__(self, "_found", found)
        object.__setattr__(self, "_inline", inline)

    def menu(self, menu: Any = "", *_a: Any, **_k: Any) -> _Recorder:
        name = menu if isinstance(menu, str) else getattr(menu, "bl_idname", "")
        if name and name not in self._found:
            self._found.append(name)
        return self

    def menu_contents(self, menu: str = "", *_a: Any, **_k: Any) -> _Recorder:
        self._inline(menu)
        return self

    def __getattr__(self, _name: str) -> Any:  # noqa: ANN401 - column(), operator(), prop()…
        return lambda *_a, **_k: self

    def __setattr__(self, _name: str, _value: Any) -> None:
        pass

    def __bool__(self) -> bool:
        return True


def menu_children(lookup: Callable[[str], Any], idname: str, context: Any) -> list[str]:
    """Submenus opened by menu `idname` (in order), by replaying its `draw`.

    `lookup(idname)` returns the menu class (None if unknown). A `draw` that raises gives
    what it had time to ask for. Never raises.
    """
    found: list[str] = []
    seen: set[str] = set()

    def run(name: str) -> None:
        if name in seen:
            return
        seen.add(name)
        cls = lookup(name)
        draw = getattr(cls, "draw", None)
        if draw is None:
            return

        class _Self:
            layout = _Recorder(found, run)
            bl_idname = name

            def __getattr__(self, attr: str) -> Any:
                value = getattr(cls, attr)
                if isinstance(value, types.FunctionType):
                    return types.MethodType(value, self)
                return value

        try:
            draw(_Self(), context)
        except Exception:  # noqa: BLE001, S110 - partial menu rather than nothing
            pass

    run(idname)
    return [m for m in found if m != idname]


def editor_menus(area_type: str) -> str | None:
    """Header menu of an editor (`VIEW3D_MT_editor_menus`…). PURE."""
    prefix = _SPACE_PREFIX.get(area_type)
    return f"{prefix}_MT_editor_menus" if prefix else None
