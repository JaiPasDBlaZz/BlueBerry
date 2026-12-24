# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""bpy values -> JSON. PURE (duck typing, NEVER imports bpy).

| Blender value                          | JSON                                         |
|----------------------------------------|----------------------------------------------|
| bool, int, str, None                   | as is                                        |
| float                                  | as is (NaN/inf -> null)                      |
| enum flag (`set`)                      | sorted list                                  |
| Vector, Euler, Color, Matrix, arrays   | list (nested for Matrix)                     |
| collection, list of structs            | list (capped at `MAX_ITEMS`)                 |
| struct / ID                            | `{"type", "name"?, "path"}`: `type` = RNA    |
|                                        | name (`Object`), `path` = Python expression  |
|                                        | that finds it (`bpy.data.objects['Cube']`)   |
"""

from __future__ import annotations

import math
from typing import Any

MAX_ITEMS = 1000
_MAX_DEPTH = 6


def to_json(value: Any, _depth: int = 0) -> Any:
    """Convert a bpy value to its JSON equivalent. Never raises. PURE."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (set, frozenset)):
        return sorted(str(v) for v in value)
    if _depth >= _MAX_DEPTH:
        return None
    try:
        if hasattr(value, "rna_type") and not hasattr(value, "__len__"):
            return struct_ref(value)
        if isinstance(value, dict):
            return {str(k): to_json(v, _depth + 1) for k, v in value.items()}
        out = []
        for item in value:  # Vector, Matrix, bpy_prop_array, collections, lists
            if len(out) >= MAX_ITEMS:
                break
            out.append(to_json(item, _depth + 1))
        return out
    except TypeError:
        return str(value)
    except Exception:  # noqa: BLE001 - invalidated struct (deleted ID…): never raises
        return None


def struct_ref(struct: Any) -> dict[str, Any]:
    """ISO reference of a struct/ID: RNA type, name (if any), Python expression. PURE."""
    ref: dict[str, Any] = {"type": struct.bl_rna.identifier}
    name = getattr(struct, "name", None)
    if isinstance(name, str):
        ref["name"] = name
    ref["path"] = repr(struct)
    return ref
