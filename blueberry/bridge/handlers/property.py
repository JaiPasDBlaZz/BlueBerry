# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handlers property.get / property.set / property.adjust: any bpy data path.

The path is written as in Python in Blender (see core/paths.py) and is resolved by
Blender itself (`path_resolve`): attributes, indices and collection keys
(`active_object.modifiers["Subdivision"].levels`, `active_object.location[2]`),
`bpy.context` root by default or `bpy.data.`. Blender validates the value type;
its refusals become 400s, a path missing from the current context a 409.

⚠️ Trusted local use (see README § Security).
"""

from __future__ import annotations

from typing import Any

from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    enum_flags_to_sets,
    err,
    ok,
)
from ...context import resolve
from ...core.values import to_json


def _path(params: dict[str, Any]) -> str | None:
    path = params.get("path")
    return path if isinstance(path, str) and path.strip() else None


def get_property(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Read a path, without changing anything. Unresolvable path: `exists=False` (200).

    params : path (required).
    """
    path = _path(params)
    if path is None:
        return err(400, "required param: path (str)")
    try:
        value = resolve.resolve(path)
    except (resolve.PathError, ValueError):
        return ok({"path": path, "value": None, "exists": False})
    return ok({"path": path, "value": to_json(value), "exists": True})


def set_property(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Assign a value at the end of a path.

    params : path, value (required); mode (optional, switch first); auto_mode.
    """
    path = _path(params)
    if path is None:
        return err(400, "required param: path (str)")
    if "value" not in params:
        return err(400, "required param: value")
    mode_err = _maybe_switch_mode(params, ctx)
    if mode_err is not None:
        return mode_err
    try:
        effective = _assign(path, params["value"])
    except resolve.PathError as e:
        return err(409, f"path unavailable in the current context: {e}")
    except (AttributeError, KeyError, IndexError) as e:
        return err(409, f"path unavailable in the current context: {e}")
    except (TypeError, ValueError) as e:
        return err(400, f"value refused by Blender: {e}")
    return ok({"path": path, "value": to_json(effective)})


def adjust_property(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Adjust a numeric property: new = current * factor + delta (remote F / Shift+F).

    params : path (required), delta and/or factor; mode, auto_mode (optional).
    """
    path = _path(params)
    if path is None:
        return err(400, "required param: path (str)")
    delta, factor = params.get("delta"), params.get("factor")
    if delta is None and factor is None:
        return err(400, "required param: delta (number) and/or factor (number)")
    for name, value in (("delta", delta), ("factor", factor)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
            return err(400, f"{name} must be a number")
    mode_err = _maybe_switch_mode(params, ctx)
    if mode_err is not None:
        return mode_err
    try:
        # Read on the write target (real Blender type: int or float), not on the
        # read value converted to JSON.
        current = _read_target(path)
    except (resolve.PathError, ValueError, AttributeError, KeyError, IndexError) as e:
        return err(409, f"path unavailable in the current context: {e}")
    if isinstance(current, bool) or not isinstance(current, (int, float)):
        return err(400, f"property.adjust requires a numeric property (path={path!r})")
    new_value: float = float(current) * float(factor if factor is not None else 1.0)
    new_value += float(delta or 0.0)
    try:
        effective = _assign(path, round(new_value) if isinstance(current, int) else new_value)
    except (TypeError, ValueError) as e:
        return err(400, f"value refused by Blender: {e}")
    except (resolve.PathError, AttributeError, KeyError, IndexError) as e:
        return err(409, f"path unavailable in the current context: {e}")
    return ok({"path": path, "previous": to_json(current), "value": to_json(effective)})


def _read_target(path: str) -> Any:
    parent, last, subscript = resolve.resolve_parent(path)
    return parent[last] if subscript else getattr(parent, str(last))


def _assign(path: str, value: Any) -> Any:
    """Write `value` at the end of `path` and re-read the effective value (clamped by Blender)."""
    parent, last, subscript = resolve.resolve_parent(path)
    if subscript:
        parent[last] = value
        return parent[last]
    if str(last).startswith("_"):
        # Blender properties never start with an underscore: Python internals stay out.
        raise ValueError(f"not a Blender property: {last!r}")
    if isinstance(value, list):
        rna = getattr(getattr(parent, "bl_rna", None), "properties", None)
        if rna is not None:
            value = enum_flags_to_sets(value, rna.get(str(last)))
    setattr(parent, str(last), value)
    return getattr(parent, str(last))


def _maybe_switch_mode(params: dict[str, Any], ctx: HandlerContext) -> CommandResult | None:
    """Switch to `mode` (mode_set vocab) if provided. None => OK."""
    required_mode = params.get("mode")
    if required_mode is None:
        return None
    if not isinstance(required_mode, str):
        return err(400, "mode must be a str (mode_set vocab)")
    return ctx.ensure_mode(required_mode, ctx.resolve_auto(params))


HANDLERS = {
    "property.set": set_property,
    "property.adjust": adjust_property,
    "property.get": get_property,
}
