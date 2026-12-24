# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared base for GETting registered bpy.types classes (the types “query”).

Introspection engine reused by the type getters: lists the registered subclasses
of a bpy.types base (Menu, Panel…) with their bl_idname, their label and the
link to the base's doc. `query.menus` is a preset of it (base = "Menu").
Mirror of `_ops_query` (the operators “query”).

THREAD: main. Imports bpy lazily.
"""

from __future__ import annotations

_DOC_BASE = "https://docs.blender.org/api/current"


def doc_type(type_name: str) -> str:
    """Link to the doc page of a bpy.types type (e.g. Menu, Panel)."""
    return f"{_DOC_BASE}/bpy.types.{type_name}.html"


def describe_type(cls: type) -> dict[str, str]:
    """Describe a registered class. ISO bpy keys: bl_idname and bl_label."""
    name = cls.__name__
    return {
        "bl_idname": str(getattr(cls, "bl_idname", name)),
        "bl_label": str(getattr(cls, "bl_label", "")),
    }


def list_subclasses(base_name: str, prefix: str | None = None) -> list[dict[str, str]]:
    """List the registered subclasses of bpy.types.<base_name> (e.g. "Menu").

    prefix: filters bl_idnames starting with this prefix (e.g. "VIEW3D_MT").
    Each entry carries a doc link to the base's page (bpy.types.<base_name>).
    """
    import bpy

    base = getattr(bpy.types, base_name, None)
    if base is None or not isinstance(base, type):
        return []
    doc = doc_type(base_name)
    out: list[dict[str, str]] = []
    for name in sorted(dir(bpy.types)):
        cls = getattr(bpy.types, name, None)
        if (
            cls is None
            or not isinstance(cls, type)
            or not issubclass(cls, base)
            or cls is base
        ):
            continue
        entry = describe_type(cls)
        if prefix and not entry["bl_idname"].startswith(prefix):
            continue
        entry["doc"] = doc
        out.append(entry)
    return out
