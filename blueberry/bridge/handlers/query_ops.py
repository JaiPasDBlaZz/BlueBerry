# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler query.ops: live catalog of bpy.ops, by family (→ GET /ops).

Thin layer over the shared introspection engine `_ops_query`: without
`category`, lists the families (object, mesh, transform…) + their doc links; with
`category=<family>`, iterates bpy.ops.<family>.* live and delegates each operator
to `_ops_query.describe_operator` (idname, label, typed params, poll, doc link).
Read-only. Mirror of the “run” (operator.run + _ops_run).
"""

from __future__ import annotations

from typing import Any

from ...bridge.handlers import _ops_query
from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    err,
    find_view3d_override,
    ok,
)


def query_ops(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """bpy.ops catalog.

    params : category (optional str) — bpy.ops family (e.g. "object"). Missing =>
             list of the available families (+ doc links).
             index (optional bool, without category) — adds `index`: all the
             operators `[{idname, label}]`, for a client-side search.
    """
    category = params.get("category")
    if category is not None and not isinstance(category, str):
        return err(400, "category must be a str")

    import bpy

    if not category:
        families = [n for n in sorted(dir(bpy.ops)) if not n.startswith("_")]
        docs = {n: _ops_query.doc_family(n) for n in families}
        result: dict[str, Any] = {"categories": families, "docs": docs, "count": len(families)}
        if params.get("index"):
            result["index"] = _index(families)
        return ok(result)

    module = getattr(bpy.ops, category, None)
    if module is None:
        return err(400, f"unknown bpy.ops family: {category!r}")

    override = find_view3d_override()
    ops: list[dict[str, Any]] = []
    for name in sorted(dir(module)):
        if name.startswith("_"):
            continue
        func = getattr(module, name, None)
        if func is None:
            continue
        ops.append(_ops_query.describe_operator(category, name, func, override))

    return ok(
        {
            "category": category,
            "doc": _ops_query.doc_family(category),
            "ops": ops,
            "count": len(ops),
        }
    )


def _index(families: list[str]) -> list[dict[str, str]]:
    """All operators, idname and label (no params or poll: lightweight)."""
    import bpy

    out: list[dict[str, str]] = []
    for family in families:
        module = getattr(bpy.ops, family, None)
        if module is None:
            continue
        for name in sorted(dir(module)):
            if name.startswith("_"):
                continue
            label = ""
            try:
                label = str(getattr(module, name).get_rna_type().name or "")
            except Exception:  # noqa: BLE001
                pass
            out.append({"idname": f"{family}.{name}", "label": label})
    return out


HANDLERS = {"query.ops": query_ops}
