# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""On-demand reads: bpy paths, objects, brushes. THREAD: main.

- `query.paths`   : values of several bpy data paths in one request (≡ GET /paths);
- `query.objects` : view layer objects (≡ GET /objects);
- `query.brushes` : local + built-in brushes (≡ GET /brushes);
- `query.brush_preview` : preview of one brush (GET /brushes/preview serves it as a PNG).

Lists (objects, brushes) are no longer re-read on every engine tick: only
when a client asks for them.
"""

from __future__ import annotations

from typing import Any

from ...bridge.handlers._shared import CommandResult, HandlerContext, err, ok
from ...context import brush_reader, resolve
from ...core.paths import MAX_WATCH_PATHS, parse_watch_paths

_MAX_OBJECTS = 500


def query_paths(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """JSON values of `paths` (null if unresolvable). params: paths (list of str)."""
    paths = parse_watch_paths(params.get("paths"))
    if not paths:
        return err(400, f"required param: paths (list of 1 to {MAX_WATCH_PATHS} paths)")
    return ok({"values": resolve.read_many(paths)})


def query_objects(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """View layer objects (name, type, active), sorted by name, capped at 500."""
    import bpy

    view_layer = bpy.context.view_layer
    active = view_layer.objects.active
    ordered = sorted(view_layer.objects, key=lambda obj: obj.name)[:_MAX_OBJECTS]
    objects = [{"name": obj.name, "type": obj.type, "active": obj == active} for obj in ordered]
    return ok({"objects": objects, "count": len(objects)})


def query_brushes(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Available brushes (local + essentials), with their asset reference."""
    return ok(brush_reader.brushes_payload())


def query_brush_previews(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Brush previews (PNG as data URL), by activation reference."""
    mode = params.get("mode")
    return ok(brush_reader.brush_previews(mode if isinstance(mode, str) and mode else None))


_ASSET_LIBRARY_TYPES = ("LOCAL", "ESSENTIALS", "CUSTOM")


def query_brush_preview(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Preview of one brush, sized for a key of a control surface (PNG as data URL).

    params : asset_library_type, relative_asset_identifier (required);
             asset_library_identifier="" (optional, tells user libraries apart).
    """
    lib_type = params.get("asset_library_type")
    rel = params.get("relative_asset_identifier")
    lib_id = params.get("asset_library_identifier") or ""
    if not lib_type or not rel:
        return err(400, "required params: asset_library_type, relative_asset_identifier")
    if not isinstance(rel, str) or not isinstance(lib_id, str):
        return err(400, "the asset reference must be made of strings")
    if lib_type not in _ASSET_LIBRARY_TYPES:
        return err(
            400,
            f"unknown asset_library_type: {lib_type!r} "
            f"(expected: {', '.join(_ASSET_LIBRARY_TYPES)})",
        )
    png = brush_reader.brush_preview_png(lib_type, lib_id, rel)
    if png is None:
        return err(404, f"brush or preview not found: {rel!r}")
    return ok({"preview": brush_reader.png_data_url(png), "size": brush_reader.KEY_PREVIEW_SIZE})


HANDLERS = {
    "query.paths": query_paths,
    "query.objects": query_objects,
    "query.brushes": query_brushes,
    "query.brush_previews": query_brush_previews,
    "query.brush_preview": query_brush_preview,
}
