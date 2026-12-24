# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Handler query.radial_controls: catalog of radial controls (wm.radial_control)
ready to be sent back as is to operator.run, grouped by mode.

WHY: without this catalog, the client has to hard-code the brushes' RNA
data paths (size, strength, angle…). Yet these paths move between Blender versions —
typically the `unified_paint_settings` which, in Blender 5.x, are **per mode**
(`tool_settings.sculpt.unified_paint_settings`) and no longer global. The bridge, which
knows the installed Blender version, generates the blocks here: the client writes no
RNA path at all and every Blender change is absorbed on the bridge side.

The blocks reproduce exactly the `radial_control_properties` helper of Blender's default
keymap (scripts/presets/keyconfig/keymap_data/blender_default.py). The native
`use_secondary` / `data_path_secondary` mechanism lets the operator itself choose
between brush.<prop> and unified.<prop> depending on the `use_unified_*` toggle — so the
client does not even need to know whether the user enabled unified settings.

Blender 5.3: the `use_unified_size/strength/weight/color` toggles moved from
`unified_paint_settings` to the **brush** (`brush.use_unified_size`, on by default for
size). The old `unified_paint_settings` toggle is still in RNA but deprecated and
no longer read: pointing `use_secondary` at it edits `brush.size` while
Blender paints with `unified_paint_settings.size` — the size “no longer changes”. The
toggle's owner is therefore detected live (RNA feature detection, no version
number). The 5.3 keymap also moves GP draw to the full template.

Each block can be used directly: `{"op":"operator.run","params": <block>}`.
The `available` / `value` keys are metadata (resolved live) that operator.run
ignores — the block stays “sendable as is”.
"""

from __future__ import annotations

from typing import Any

from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
    err,
    ok,
)
from ...context import resolve
from ...core.values import to_json

# Per-mode spec (mode_set vocab): (tool_settings paint attribute, flags).
# Exact copy of the _template_paint_radial_control(...) calls of the Blender 5.1 keymap:
#   sculpt(rotation), image_paint(rotation, secondary_rotation, color, zoom),
#   vertex_paint(rotation, color), weight_paint() + a Ctrl+F on `weight`,
#   gpencil_sculpt_paint(), gpencil_vertex_paint(), gpencil_weight_paint() + `weight`.
# `simple`: up to Blender 5.2, the GP draw keymap does NOT use the template — just
# a bare data_path_primary, without unified or rotation/color (see km_grease_pencil_paint_mode).
# Since 5.3 it calls _template_paint_radial_control("gpencil_paint"): `simple` is
# then ignored (see build_catalog(toggles_on_brush=True)).
_MODE_SPECS: dict[str, tuple[str, dict[str, bool]]] = {
    "SCULPT": ("sculpt", {"rotation": True}),
    "TEXTURE_PAINT": (
        "image_paint",
        {"rotation": True, "secondary_rotation": True, "color": True, "zoom": True},
    ),
    "VERTEX_PAINT": ("vertex_paint", {"rotation": True, "color": True}),
    "WEIGHT_PAINT": ("weight_paint", {"weight": True}),
    "PAINT_GREASE_PENCIL": ("gpencil_paint", {"simple": True}),
    "SCULPT_GREASE_PENCIL": ("gpencil_sculpt_paint", {}),
    "VERTEX_GREASE_PENCIL": ("gpencil_vertex_paint", {}),
    "WEIGHT_GREASE_PENCIL": ("gpencil_weight_paint", {"weight": True}),
}


def _radial_control_args(
    paint: str,
    prop: str,
    *,
    secondary_prop: str | None,
    secondary_rotation: bool = False,
    color: bool = False,
    zoom: bool = False,
    toggles_on_brush: bool = False,
) -> dict[str, Any]:
    """Replica of `radial_control_properties` (keymap_data/blender_default.py).

    Produces the native kwargs of wm.radial_control. `secondary_prop` is the name of the
    unified boolean (e.g. "use_unified_size"); None for angle controls that have
    no unified variant. `toggles_on_brush`: Blender ≥ 5.3, the
    `use_unified_*` toggles live on the brush and no longer on unified_paint_settings.
    """
    brush_path = f"tool_settings.{paint}.brush"
    unified_path = f"tool_settings.{paint}.unified_paint_settings"
    toggle_path = brush_path if toggles_on_brush else unified_path
    rotation = "mask_texture_slot.angle" if secondary_rotation else "texture_slot.angle"
    return {
        "data_path_primary": f"{brush_path}.{prop}",
        "data_path_secondary": f"{unified_path}.{prop}" if secondary_prop else "",
        "use_secondary": f"{toggle_path}.{secondary_prop}" if secondary_prop else "",
        "rotation_path": f"{brush_path}.{rotation}",
        "color_path": f"{brush_path}.cursor_color_add",
        "fill_color_path": f"{brush_path}.color" if color else "",
        "fill_color_override_path": f"{unified_path}.color" if color else "",
        "fill_color_override_test_path": f"{toggle_path}.use_unified_color" if color else "",
        "zoom_path": "space_data.zoom" if zoom else "",
        "image_id": brush_path,
        "secondary_tex": secondary_rotation,
    }


def _controls_for_mode(
    paint: str, flags: dict[str, bool], *, toggles_on_brush: bool
) -> dict[str, dict[str, Any]]:
    """Native args of each control (size/strength/[weight]/[angle]/[mask_angle])."""
    if flags.get("simple") and not toggles_on_brush:
        # GP draw ≤ 5.2: the keymap passes ONLY data_path_primary (no unified).
        return {
            prop: {"data_path_primary": f"tool_settings.{paint}.brush.{prop}"}
            for prop in ("size", "strength")
        }

    color = flags.get("color", False)
    secondary_rotation = flags.get("secondary_rotation", False)
    tob = toggles_on_brush
    controls: dict[str, dict[str, Any]] = {
        "size": _radial_control_args(
            paint, "size", secondary_prop="use_unified_size",
            secondary_rotation=secondary_rotation, color=color, zoom=flags.get("zoom", False),
            toggles_on_brush=tob,
        ),
        "strength": _radial_control_args(
            paint, "strength", secondary_prop="use_unified_strength",
            secondary_rotation=secondary_rotation, color=color, toggles_on_brush=tob,
        ),
    }
    if flags.get("weight"):
        # Ctrl+F of the weight modes (mesh and GP): brush weight, dedicated unified.
        controls["weight"] = _radial_control_args(
            paint, "weight", secondary_prop="use_unified_weight", toggles_on_brush=tob,
        )
    if flags.get("rotation"):
        controls["angle"] = _radial_control_args(
            paint, "texture_slot.angle", secondary_prop=None, color=color,
            toggles_on_brush=tob,
        )
    if secondary_rotation:
        controls["mask_angle"] = _radial_control_args(
            paint, "mask_texture_slot.angle", secondary_prop=None,
            secondary_rotation=secondary_rotation, color=color, toggles_on_brush=tob,
        )
    return controls


def build_catalog(
    modes: list[str], *, toggles_on_brush: bool = False
) -> dict[str, dict[str, dict[str, Any]]]:
    """Pure catalog (no bpy): {mode: {control: operator.run block}}.

    Each block = {"idname", "args", "mode"} — can be passed directly to operator.run
    (the mode switch is included so that the block is self-contained).
    `toggles_on_brush`: Blender ≥ 5.3 layout (see `_unified_toggles_on_brush`).
    """
    catalog: dict[str, dict[str, dict[str, Any]]] = {}
    for mode in modes:
        paint, flags = _MODE_SPECS[mode]
        controls = _controls_for_mode(paint, flags, toggles_on_brush=toggles_on_brush)
        catalog[mode] = {
            name: {"idname": "wm.radial_control", "args": args, "mode": mode}
            for name, args in controls.items()
        }
    return catalog


def _unified_toggles_on_brush() -> bool:
    """True if the current Blender carries the `use_unified_*` toggles on the Brush (≥ 5.3).

    RNA feature detection rather than a version comparison: robust to backports and
    intermediate builds. Outside Blender (no bpy) => False (≤ 5.2 layout).
    """
    try:
        import bpy
    except ImportError:
        return False
    try:
        return "use_unified_size" in bpy.types.Brush.bl_rna.properties
    except Exception:  # noqa: BLE001 — best-effort detection, never raises
        return False


def _annotate_live(catalog: dict[str, dict[str, dict[str, Any]]]) -> None:
    """Enrich each block with `available` (data_path_primary resolvable) + `value`.

    Non-intrusive: no mode switch, no write. `available` reflects the current
    state (e.g. False if no active brush in this mode); `value` is only present
    if it is resolvable. Any resolution error => available=False (never raises).
    Outside Blender (no bpy), we leave the raw catalog, without annotation.
    """
    try:
        import bpy  # noqa: F401 - outside Blender: raw catalog, no annotation
    except ImportError:
        return

    for controls in catalog.values():
        for block in controls.values():
            path = block["args"]["data_path_primary"]
            try:
                block["value"] = to_json(resolve.resolve(path))
                block["available"] = True
            except Exception:  # noqa: BLE001 — any failed resolution = unavailable
                block["available"] = False


def query_radial_controls(params: dict[str, Any], ctx: HandlerContext) -> CommandResult:
    """Catalog of radial controls per mode, ready for operator.run.

    params : mode (optional str, mode_set vocab) — restricts to a single mode.
    result : { "<MODE>": { "<control>": {idname, args, mode, available, value?} } }.
    """
    mode = params.get("mode")
    if mode is not None:
        if not isinstance(mode, str):
            return err(400, "mode must be a str (mode_set vocab)")
        if mode not in _MODE_SPECS:
            return err(
                400,
                f"mode without radial controls: {mode!r} "
                f"(expected: {', '.join(sorted(_MODE_SPECS))})",
            )
        modes = [mode]
    else:
        modes = sorted(_MODE_SPECS)

    catalog = build_catalog(modes, toggles_on_brush=_unified_toggles_on_brush())
    _annotate_live(catalog)
    return ok(catalog)


HANDLERS = {"query.radial_controls": query_radial_controls}
