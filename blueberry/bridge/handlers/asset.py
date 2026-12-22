# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handlers material.apply, object.add, node_group.add: use an asset or a local data-block.

Same parameters as `brush.activate`: `asset_library_type`, `relative_asset_identifier`
(required) and `asset_library_identifier`. Each one is a single undo step.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from ...bridge.handlers._assets import AssetNotFoundError, asset_datablock
from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    err,
    find_area_override,
    find_view3d_override,
    ok,
)
from ...core import pointer
from ...core.logging import get_logger

log = get_logger(__name__)

# Tree type (also the `Area.ui_type` of its editor) -> node that holds a group.
GROUP_NODES = {
    "GeometryNodeTree": "GeometryNodeGroup",
    "ShaderNodeTree": "ShaderNodeGroup",
    "CompositorNodeTree": "CompositorNodeGroup",
    "TextureNodeTree": "TextureNodeGroup",
}


def _reference(params: dict[str, Any]) -> tuple[str, str, str] | None:
    lib_type = params.get("asset_library_type")
    rel = params.get("relative_asset_identifier")
    lib_id = params.get("asset_library_identifier", "")
    if not (isinstance(lib_type, str) and isinstance(rel, str) and isinstance(lib_id, str)):
        return None
    return (lib_type, lib_id, rel) if lib_type and rel else None


def _bad_reference() -> CommandResult:
    return err(400, "required params: asset_library_type, relative_asset_identifier (str)")


@contextmanager
def _override(override: dict[str, Any] | None) -> Iterator[None]:
    import bpy

    if override is None:
        yield
        return
    with bpy.context.temp_override(**override):
        yield


def _undo_push(message: str) -> None:
    import bpy

    try:
        bpy.ops.ed.undo_push(message=message)
    except RuntimeError as e:  # no undo here (background mode…)
        log.debug("undo step not recorded: %s", e)


def apply_material(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Put a material in the active slot of the active object (created if it has none)."""
    ref = _reference(params)
    if ref is None:
        return _bad_reference()
    import bpy

    with _override(find_view3d_override()):
        obj = getattr(bpy.context, "active_object", None)
        if obj is None:
            return err(409, "no active object to apply the material to")
        if not hasattr(obj.data, "materials"):
            return err(409, f"{obj.name!r} cannot have a material")
        try:
            material, _local = asset_datablock(*ref, "Material")
        except AssetNotFoundError as e:
            return err(404, str(e))
        try:
            obj.active_material = material
        except (AttributeError, TypeError, RuntimeError) as e:
            return err(409, f"material refused by {obj.name!r}: {e}")
        if obj.active_material != material:
            return err(409, f"material refused by {obj.name!r}")
        _undo_push(f"Apply {material.name}")
        return ok({"material": material.name, "object": obj.name})


def add_object(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Add an object to the scene at the 3D cursor, selected and active.

    From the open file, it is a duplicate. An object appended with others (parent,
    armature…) brings them along, and they all keep their place.
    """
    ref = _reference(params)
    if ref is None:
        return _bad_reference()
    import bpy

    mode_err = ctx.ensure_mode("OBJECT", ctx.resolve_auto(params))
    if mode_err is not None:
        return mode_err
    with _override(find_view3d_override()):
        before = {o.session_uid for o in bpy.data.objects}
        try:
            obj, local = asset_datablock(*ref, "Object")
        except AssetNotFoundError as e:
            return err(404, str(e))
        for selected in list(bpy.context.selected_objects):
            selected.select_set(False)
        if local:
            # Blender's own duplicate: follows Preferences > Editing > Duplicate Data.
            bpy.ops.object.add_named("EXEC_DEFAULT", name=obj.name, session_uid=obj.session_uid)
        added = [o for o in bpy.data.objects if o.session_uid not in before]
        if local:
            obj = added[0] if added else None
        if obj is None:
            return err(409, "object not added to the scene")
        if not local:
            for new in added:
                bpy.context.collection.objects.link(new)
        if len(added) == 1 and obj.parent is None:
            obj.location = bpy.context.scene.cursor.location
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        _undo_push(f"Add {obj.name}")
        return ok({"object": obj.name})


def add_node_group(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Use a node group where it belongs.

    A Geometry Nodes modifier goes on the active object, unless the mouse is over a
    Geometry Nodes editor. Any other group becomes a node in the editor of its type.
    """
    ref = _reference(params)
    if ref is None:
        return _bad_reference()
    import bpy

    try:
        tree, _local = asset_datablock(*ref, "NodeTree")
    except AssetNotFoundError as e:
        return err(404, str(e))
    kind = tree.bl_idname
    hovered = pointer.hovered()
    in_editor = hovered is not None and hovered.ui_type == kind
    if getattr(tree, "is_modifier", False) and not in_editor:
        with _override(find_view3d_override()):
            result = _add_modifier(tree)
    elif kind in GROUP_NODES:
        result = _add_group_node(tree, kind)
    else:
        result = err(409, f"no editor for a {kind}")
    if result["status"] == "ok":
        _undo_push(f"Add {tree.name}")
    elif not tree.users:
        bpy.data.node_groups.remove(tree)  # appended for nothing
    return result


def _add_modifier(tree: Any) -> CommandResult:  # noqa: ANN401 - bpy.types.NodeTree
    import bpy

    obj = getattr(bpy.context, "active_object", None)
    if obj is None:
        return err(409, "no active object to add the modifier to")
    try:
        modifier = obj.modifiers.new(tree.name, "NODES")
    except (RuntimeError, TypeError) as e:
        return err(409, f"modifier refused by {obj.name!r}: {e}")
    if modifier is None:
        return err(409, f"{obj.name!r} cannot have a Geometry Nodes modifier")
    modifier.node_group = tree
    return ok({"node_group": tree.name, "object": obj.name, "modifier": modifier.name})


def _add_group_node(tree: Any, kind: str) -> CommandResult:  # noqa: ANN401 - bpy.types.NodeTree
    import bpy

    override = find_area_override(kind)
    if override is None:
        return err(409, f"no editor open in Blender for a {kind}")
    edited = getattr(override["area"].spaces.active, "edit_tree", None)
    if edited is None:
        return err(409, "no node tree open in the node editor")
    try:
        node = edited.nodes.new(GROUP_NODES[kind])
    except RuntimeError as e:
        return err(409, f"node refused: {e}")
    node.node_tree = tree
    if node.node_tree != tree:  # a group cannot contain itself
        edited.nodes.remove(node)
        return err(409, f"{tree.name!r} cannot be added to {edited.name!r}")
    node.location = _node_location(override, bpy.context.preferences.system.ui_scale)
    for other in edited.nodes:
        other.select = other == node
    edited.nodes.active = node
    return ok({"node_group": tree.name, "node_tree": edited.name, "node": node.name})


def _node_location(override: dict[str, Any], ui_scale: float) -> tuple[float, float]:
    """Under the mouse if it is over the editor, otherwise the middle of the view."""
    region = override["region"]
    x, y = region.width // 2, region.height // 2
    hovered = pointer.hovered()
    if hovered is not None and hovered.area_ptr == override["area"].as_pointer():
        mouse_x, mouse_y = hovered.x - region.x, hovered.y - region.y
        if 0 <= mouse_x < region.width and 0 <= mouse_y < region.height:
            x, y = mouse_x, mouse_y
    view_x, view_y = region.view2d.region_to_view(x, y)
    return view_x / ui_scale, view_y / ui_scale


HANDLERS = {
    "material.apply": apply_material,
    "object.add": add_object,
    "node_group.add": add_node_group,
}
