# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Static tables of Blender modes. SINGLE source, ISO bpy. NEVER imports bpy.

All the “mode ↔ bpy.context.mode ↔ paint ↔ brush flag ↔ keymaps” knowledge
lives here, in the pure layer, so it can be imported by `context/`, `bridge/` AND `ui/`
without breaking the dependency rules (see docs/ARCHITECTURE.md).

Values come from Blender itself (read on 5.1):
- mode vocabulary = `mode` enum of `bpy.ops.object.mode_set`;
- paint attributes = `bpy.context.tool_settings.<attr>`;
- brush flags = `mode` / `mode_prop` / `brush_type_prop` declarations of the asset
  shelves `VIEW3D_AST_brush_*` (scripts/startup/bl_ui/space_view3d.py);
- keymap names = `scripts/presets/keyconfig/keymap_data/blender_default.py` and
  `scripts/modules/bl_keymap_utils/keymap_hierarchy.py`.
"""

from __future__ import annotations

# Command mode vocabulary = values accepted by object.mode_set.
# Mapped to the possible values of bpy.context.mode (which differ: a mode_set
# "EDIT" gives EDIT_MESH/EDIT_CURVE/... depending on the object type, "VERTEX_PAINT" gives
# PAINT_VERTEX, "PARTICLE_EDIT" gives PARTICLE, etc.). Grease Pencil v3 modes,
# however, carry the SAME identifier on both sides (PAINT_GREASE_PENCIL…).
MODE_SET_TO_CONTEXT: dict[str, frozenset[str]] = {
    "OBJECT": frozenset({"OBJECT"}),
    "EDIT": frozenset(
        {
            "EDIT_MESH",
            "EDIT_CURVE",
            "EDIT_CURVES",
            "EDIT_SURFACE",
            "EDIT_TEXT",
            "EDIT_ARMATURE",
            "EDIT_METABALL",
            "EDIT_LATTICE",
            "EDIT_GREASE_PENCIL",
            "EDIT_POINTCLOUD",
        }
    ),
    "SCULPT": frozenset({"SCULPT"}),
    "VERTEX_PAINT": frozenset({"PAINT_VERTEX"}),
    "WEIGHT_PAINT": frozenset({"PAINT_WEIGHT"}),
    "TEXTURE_PAINT": frozenset({"PAINT_TEXTURE"}),
    "POSE": frozenset({"POSE"}),
    "PARTICLE_EDIT": frozenset({"PARTICLE"}),
    "SCULPT_CURVES": frozenset({"SCULPT_CURVES"}),
    # Grease Pencil v3 (Blender 4.3+): identical on the mode_set and context.mode sides.
    "PAINT_GREASE_PENCIL": frozenset({"PAINT_GREASE_PENCIL"}),
    "SCULPT_GREASE_PENCIL": frozenset({"SCULPT_GREASE_PENCIL"}),
    "WEIGHT_GREASE_PENCIL": frozenset({"WEIGHT_GREASE_PENCIL"}),
    "VERTEX_GREASE_PENCIL": frozenset({"VERTEX_GREASE_PENCIL"}),
}

# Reverse: bpy.context.mode -> command mode (mode_set vocabulary).
CONTEXT_TO_MODE_SET: dict[str, str] = {
    ctx: cmd_mode
    for cmd_mode, ctx_set in MODE_SET_TO_CONTEXT.items()
    for ctx in ctx_set
}

# Command mode -> bpy.context.tool_settings attribute holding the mode's Paint
# (hence `.brush` and, in Blender 5.x, `.unified_paint_settings` PER MODE).
PAINT_ATTR_BY_MODE: dict[str, str] = {
    "SCULPT": "sculpt",
    "VERTEX_PAINT": "vertex_paint",
    "WEIGHT_PAINT": "weight_paint",
    "TEXTURE_PAINT": "image_paint",
    "SCULPT_CURVES": "curves_sculpt",
    "PAINT_GREASE_PENCIL": "gpencil_paint",
    "SCULPT_GREASE_PENCIL": "gpencil_sculpt_paint",
    "WEIGHT_GREASE_PENCIL": "gpencil_weight_paint",
    "VERTEX_GREASE_PENCIL": "gpencil_vertex_paint",
}

# Brush-carrying modes -> brush mode flag.
# Exact copy of the VIEW3D_AST_brush_* asset shelves (mode / mode_prop).
# Blender 4.3+: a Brush has NO `.type` attribute — the mode is read from these flags.
# Caution: the 3 GP sub-modes other than drawing use `use_<x>_grease_pencil`
# (and NOT `use_paint_<x>_grease_pencil`).
BRUSH_MODE_FLAGS: tuple[tuple[str, str], ...] = (
    ("SCULPT", "use_paint_sculpt"),
    ("VERTEX_PAINT", "use_paint_vertex"),
    ("WEIGHT_PAINT", "use_paint_weight"),
    ("TEXTURE_PAINT", "use_paint_image"),
    ("SCULPT_CURVES", "use_paint_sculpt_curves"),
    ("PAINT_GREASE_PENCIL", "use_paint_grease_pencil"),
    ("SCULPT_GREASE_PENCIL", "use_sculpt_grease_pencil"),
    ("VERTEX_GREASE_PENCIL", "use_vertex_grease_pencil"),
    ("WEIGHT_GREASE_PENCIL", "use_weight_grease_pencil"),
)

# bpy.context.mode -> names of the Blender keymaps specific to that mode, from most specific
# to least specific. Names missing from the current keyconfig are simply ignored
# by the reader (cross-version robustness).
KEYMAPS_BY_CONTEXT_MODE: dict[str, tuple[str, ...]] = {
    "OBJECT": ("Object Mode",),
    "EDIT_MESH": ("Mesh",),
    "EDIT_CURVE": ("Curve",),
    "EDIT_SURFACE": ("Curve",),
    "EDIT_CURVES": ("Curves",),
    "EDIT_TEXT": ("Font",),
    "EDIT_ARMATURE": ("Armature",),
    "EDIT_METABALL": ("Metaball",),
    "EDIT_LATTICE": ("Lattice",),
    "EDIT_POINTCLOUD": ("Point Cloud",),
    "POSE": ("Pose",),
    "SCULPT": ("Sculpt",),
    "PAINT_VERTEX": (
        "Vertex Paint",
        "Paint Vertex Selection (Weight, Vertex)",
        "Paint Face Mask (Weight, Vertex, Texture)",
    ),
    "PAINT_WEIGHT": (
        "Weight Paint",
        "Paint Vertex Selection (Weight, Vertex)",
        "Paint Face Mask (Weight, Vertex, Texture)",
    ),
    "PAINT_TEXTURE": ("Image Paint", "Paint Face Mask (Weight, Vertex, Texture)"),
    "SCULPT_CURVES": ("Sculpt Curves",),
    "PARTICLE": ("Particle",),
    "PAINT_GREASE_PENCIL": (
        "Grease Pencil Draw Mode",
        "Grease Pencil Brush Stroke",
        "Grease Pencil Fill Tool",
    ),
    "EDIT_GREASE_PENCIL": ("Grease Pencil Edit Mode", "Grease Pencil Selection"),
    "SCULPT_GREASE_PENCIL": ("Grease Pencil Sculpt Mode", "Grease Pencil Selection"),
    "WEIGHT_GREASE_PENCIL": ("Grease Pencil Weight Paint",),
    "VERTEX_GREASE_PENCIL": ("Grease Pencil Vertex Paint", "Grease Pencil Selection"),
}

# Keymaps active whatever the mode (from most specific to most general).
GENERIC_KEYMAPS: tuple[str, ...] = (
    "3D View",
    "Object Non-modal",
    "Frames",
    "Screen",
    "Window",
)


def paint_attr_for_context_mode(context_mode: str) -> str | None:
    """tool_settings attribute holding the Paint, from a bpy.context.mode value.

    None if the mode carries no brush (OBJECT, EDIT_MESH, POSE…). PURE.
    """
    mode = CONTEXT_TO_MODE_SET.get(context_mode)
    return PAINT_ATTR_BY_MODE.get(mode) if mode is not None else None


def keymap_names_for_context_mode(
    context_mode: str, include_generic: bool = True
) -> tuple[str, ...]:
    """Names of the Blender keymaps active for this bpy.context.mode, most specific first.

    An unknown mode returns only the generic keymaps (never raises). PURE.
    """
    names = KEYMAPS_BY_CONTEXT_MODE.get(context_mode, ())
    return names + GENERIC_KEYMAPS if include_generic else names
