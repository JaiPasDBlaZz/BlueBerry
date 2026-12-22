# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared base for GETting bpy.ops operators (the “query”).

Introspection engine reused by the getters: links to the Blender docs,
typed param schema (RNA), availability in the current mode (poll) and
description. `query.ops` iterates a family and delegates each operator to
`describe_operator`. Mirror of `_ops_run` (the “run”).

THREAD: main. Imports bpy lazily.
"""

from __future__ import annotations

from typing import Any

_DOC_BASE = "https://docs.blender.org/api/current"


def doc_family(family: str) -> str:
    """Link to the doc page of a bpy.ops family (e.g. transform)."""
    return f"{_DOC_BASE}/bpy.ops.{family}.html"


def doc_operator(family: str, op: str) -> str:
    """Deep link (anchor) to an operator's doc (e.g. transform.bend)."""
    return f"{_DOC_BASE}/bpy.ops.{family}.html#bpy.ops.{family}.{op}"


def describe_operator(
    family: str, op: str, func: Any, override: dict[str, Any] | None
) -> dict[str, Any]:
    """Describe an operator: idname, label, description, doc link, poll, typed params."""
    label = ""
    description = ""
    params: dict[str, Any] = {}
    try:
        rna = func.get_rna_type()
        label = str(getattr(rna, "name", "") or "")
        description = str(getattr(rna, "description", "") or "")
        params = read_op_params(rna)
    except Exception:  # noqa: BLE001
        pass
    return {
        "idname": f"{family}.{op}",
        "name": op,
        "label": label,
        "description": description,
        "doc": doc_operator(family, op),
        "poll": poll_operator(func, override),
        "params": params,
    }


def poll_operator(func: Any, override: dict[str, Any] | None) -> bool:
    """Tell whether the operator can run in the current context (poll)."""
    import bpy

    try:
        if override is not None:
            with bpy.context.temp_override(**override):
                return bool(func.poll())
        return bool(func.poll())
    except Exception:  # noqa: BLE001
        return False


def read_op_params(rna: Any) -> dict[str, Any]:
    """Extract the typed schema of an operator's properties (excluding internal/hidden).

    Each param: `type`, `required`, and depending on the type `label`, `description`,
    `default`, `min` / `max` (hard bounds), `soft_min` / `soft_max` (slider bounds),
    `step`, `precision`, `subtype`, `unit`, `array_length`, `enum` (identifiers),
    `enum_items` (`{id, label, description}`) and `enum_flag` (multiple values).
    Enough for a client to draw the right field without knowing the operator.
    """
    out: dict[str, Any] = {}
    try:
        properties = rna.properties
    except Exception:  # noqa: BLE001
        return out
    for prop in properties:
        try:
            ident = prop.identifier
            if ident == "rna_type":
                continue
            if getattr(prop, "is_hidden", False) or getattr(prop, "is_readonly", False):
                continue
            out[ident] = _describe_param(prop)
        except Exception:  # noqa: BLE001
            continue
    return out


def _describe_param(prop: Any) -> dict[str, Any]:
    kind = str(getattr(prop, "type", "")).lower()
    entry: dict[str, Any] = {
        "type": kind,
        "required": bool(getattr(prop, "is_required", False)),
    }
    label = str(getattr(prop, "name", "") or "")
    if label:
        entry["label"] = label
    description = str(getattr(prop, "description", "") or "")
    if description:
        entry["description"] = description
    array_length = int(getattr(prop, "array_length", 0) or 0)
    if array_length:
        entry["array_length"] = array_length
    subtype = str(getattr(prop, "subtype", "") or "")
    if subtype and subtype != "NONE":
        entry["subtype"] = subtype
    unit = str(getattr(prop, "unit", "") or "")
    if unit and unit != "NONE":
        entry["unit"] = unit
    if kind in ("int", "float"):
        for key, attr in (
            ("min", "hard_min"),
            ("max", "hard_max"),
            ("soft_min", "soft_min"),
            ("soft_max", "soft_max"),
            ("step", "step"),
        ):
            value = getattr(prop, attr, None)
            if isinstance(value, (int, float)):
                entry[key] = value
        if kind == "float":
            precision = getattr(prop, "precision", None)
            if isinstance(precision, int):
                entry["precision"] = precision
    if kind == "enum":
        flag = bool(getattr(prop, "is_enum_flag", False))
        if flag:
            entry["enum_flag"] = True
        try:
            items = list(prop.enum_items)
            entry["enum"] = [e.identifier for e in items]
            entry["enum_items"] = [
                {
                    "id": e.identifier,
                    "label": str(e.name or e.identifier),
                    "description": str(e.description or ""),
                }
                for e in items
            ]
        except Exception:  # noqa: BLE001
            pass
    default = _default(prop, kind, array_length)
    if default is not None:
        entry["default"] = default
    return entry


def _default(prop: Any, kind: str, array_length: int) -> Any:
    """Default value as JSON (list for an array, sorted set for a multi-value
    enum); None if it is not readable."""
    try:
        if kind == "enum":
            if getattr(prop, "is_enum_flag", False):
                return sorted(str(v) for v in prop.default_flag)
            return str(prop.default) if prop.default else None
        if kind == "string":
            return str(prop.default)
        if kind in ("int", "float", "boolean"):
            if array_length:
                return [_scalar(v, kind) for v in prop.default_array]
            return _scalar(prop.default, kind)
    except Exception:  # noqa: BLE001
        return None
    return None


def _scalar(value: Any, kind: str) -> Any:
    if kind == "boolean":
        return bool(value)
    if kind == "int":
        return int(value)
    return float(value)
