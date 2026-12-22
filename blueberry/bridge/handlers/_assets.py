# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Data-blocks named by an asset reference: materials, objects, node groups. THREAD: main.

A reference has the three fields of Blender's own operators (`brush.asset_activate`…):
`asset_library_type`, `asset_library_identifier`, `relative_asset_identifier`
(`<file>.blend/Material/<name>`, or `Material/<name>` in the open file). Those operators
need the asset list to be loaded already, which a key press cannot wait for: here the
.blend is read directly, with Blender's “Append (Reuse Data)”.
"""

from __future__ import annotations

from typing import Any

from ...context.brush_reader import _asset_roots, _path_in_root

# Folder of a .blend (and of `relative_asset_identifier`) -> `bpy.data` collection.
COLLECTIONS = {"Material": "materials", "Object": "objects", "NodeTree": "node_groups"}


class AssetNotFoundError(Exception):
    """The reference leads to nothing (library, file or name)."""


def split_reference(rel: str, folder: str) -> tuple[str, str] | None:
    """`dir/a.blend/Material/Red` -> (`dir/a.blend`, `Red`); file "" in the open file. PURE."""
    if rel.startswith(f"{folder}/"):
        file, name = "", rel.removeprefix(f"{folder}/")
    else:
        stem, found, name = rel.partition(f".blend/{folder}/")
        if not found or not stem:
            return None
        file = f"{stem}.blend"
    return (file, name) if name else None


def asset_datablock(lib_type: str, lib_id: str, rel: str, folder: str) -> tuple[Any, bool]:
    """(data-block, local) of a reference, appended to the open file if needed.

    `local`: it was already a data-block of the open file. An appended material or node
    group is reused the next times; an object is a new one each time, sharing its data.
    Raises AssetNotFoundError.
    """
    import os

    import bpy

    parts = split_reference(rel, folder)
    if parts is None:
        raise AssetNotFoundError(f"not a {folder} reference: {rel!r}")
    file, name = parts
    collection = COLLECTIONS[folder]
    if lib_type == "LOCAL":
        return _local(collection, name), True
    essentials, roots = _asset_roots()
    if lib_type == "ESSENTIALS":
        root = essentials
    elif lib_type == "CUSTOM":
        root = roots.get(lib_id, "")
    else:
        raise AssetNotFoundError(f"unsupported asset library: {lib_type}")
    if not root:
        raise AssetNotFoundError(f"asset library not found: {lib_id or lib_type}")
    path = _path_in_root(root, file) if file else None
    if path is None or not os.path.isfile(path):
        raise AssetNotFoundError(f"file not found in the asset library: {file!r}")
    if bpy.data.filepath and os.path.realpath(bpy.data.filepath) == os.path.realpath(path):
        return _local(collection, name), True  # Blender cannot append a file to itself
    with bpy.data.libraries.load(
        path, link=False, reuse_local_id=True, clear_asset_data=True
    ) as (src, dst):
        found = name in getattr(src, collection)
        if found:
            setattr(dst, collection, [name])
    datablock = getattr(dst, collection)[0] if found else None
    if datablock is None:
        raise AssetNotFoundError(f"{folder} {name!r} not found in {file!r}")
    return datablock, False


def _local(collection: str, name: str) -> Any:  # noqa: ANN401 - bpy.types.ID
    import bpy

    blocks = getattr(bpy.data, collection)
    datablock = blocks.get((name, None)) or blocks.get(name)  # own data first, then linked
    if datablock is None:
        raise AssetNotFoundError(f"{name!r} not found in the open file")
    return datablock
