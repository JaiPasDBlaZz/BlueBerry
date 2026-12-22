# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mode table tests (core/modes.py) — pure data, ISO Blender."""

from __future__ import annotations

from blueberry.bridge.modes import modes_schema
from blueberry.core.modes import (
    BRUSH_MODE_FLAGS,
    CONTEXT_TO_MODE_SET,
    GENERIC_KEYMAPS,
    KEYMAPS_BY_CONTEXT_MODE,
    MODE_SET_TO_CONTEXT,
    PAINT_ATTR_BY_MODE,
    keymap_names_for_context_mode,
    paint_attr_for_context_mode,
)

# The 5 Grease Pencil v3 contexts (Blender 4.3+), read from bpy.context.mode.
GREASE_PENCIL_CONTEXT_MODES = (
    "PAINT_GREASE_PENCIL",
    "EDIT_GREASE_PENCIL",
    "SCULPT_GREASE_PENCIL",
    "WEIGHT_GREASE_PENCIL",
    "VERTEX_GREASE_PENCIL",
)


def test_context_to_mode_set_is_exact_inverse() -> None:
    for context_mode, mode_set in CONTEXT_TO_MODE_SET.items():
        assert context_mode in MODE_SET_TO_CONTEXT[mode_set]


def test_every_grease_pencil_context_is_mapped() -> None:
    """The original bug: PAINT_GREASE_PENCIL was mapped nowhere."""
    for context_mode in GREASE_PENCIL_CONTEXT_MODES:
        assert context_mode in CONTEXT_TO_MODE_SET
    # GP draw carries the SAME identifier on the mode_set side and the context.mode side.
    assert CONTEXT_TO_MODE_SET["PAINT_GREASE_PENCIL"] == "PAINT_GREASE_PENCIL"
    # GP edit, however, goes through the generic "EDIT" mode_set.
    assert CONTEXT_TO_MODE_SET["EDIT_GREASE_PENCIL"] == "EDIT"
    # Blender spells it without an underscore (checked on bpy 5.0.1).
    assert CONTEXT_TO_MODE_SET["EDIT_POINTCLOUD"] == "EDIT"


def test_mode_set_vocabulary_matches_blender_enum() -> None:
    """Vocabulaire = enum `mode` de bpy.ops.object.mode_set (Blender 5.1)."""
    assert set(MODE_SET_TO_CONTEXT) == {
        "OBJECT",
        "EDIT",
        "POSE",
        "SCULPT",
        "VERTEX_PAINT",
        "WEIGHT_PAINT",
        "TEXTURE_PAINT",
        "PARTICLE_EDIT",
        "SCULPT_CURVES",
        "PAINT_GREASE_PENCIL",
        "SCULPT_GREASE_PENCIL",
        "WEIGHT_GREASE_PENCIL",
        "VERTEX_GREASE_PENCIL",
    }


def test_paint_attr_for_context_mode() -> None:
    assert paint_attr_for_context_mode("PAINT_GREASE_PENCIL") == "gpencil_paint"
    assert paint_attr_for_context_mode("SCULPT_GREASE_PENCIL") == "gpencil_sculpt_paint"
    assert paint_attr_for_context_mode("PAINT_VERTEX") == "vertex_paint"
    # Modes without brushes (or unknown) -> None, never raises.
    assert paint_attr_for_context_mode("OBJECT") is None
    assert paint_attr_for_context_mode("EDIT_MESH") is None
    assert paint_attr_for_context_mode("PAS_UN_MODE") is None


def test_brush_flags_cover_every_paint_mode() -> None:
    """A brush-carrying mode = a brush flag (asset shelves VIEW3D_AST_brush_*)."""
    assert {mode for mode, _flag in BRUSH_MODE_FLAGS} == set(PAINT_ATTR_BY_MODE)
    flags = dict(BRUSH_MODE_FLAGS)
    # Blender 5.1 trap: only GP draw uses use_paint_*; the other 3 do not.
    assert flags["PAINT_GREASE_PENCIL"] == "use_paint_grease_pencil"
    assert flags["SCULPT_GREASE_PENCIL"] == "use_sculpt_grease_pencil"
    assert flags["VERTEX_GREASE_PENCIL"] == "use_vertex_grease_pencil"
    assert flags["WEIGHT_GREASE_PENCIL"] == "use_weight_grease_pencil"


def test_keymap_names_specific_then_generic() -> None:
    names = keymap_names_for_context_mode("PAINT_GREASE_PENCIL")
    assert names[0] == "Grease Pencil Draw Mode"
    assert names[: len(KEYMAPS_BY_CONTEXT_MODE["PAINT_GREASE_PENCIL"])] == (
        KEYMAPS_BY_CONTEXT_MODE["PAINT_GREASE_PENCIL"]
    )
    assert names[-len(GENERIC_KEYMAPS) :] == GENERIC_KEYMAPS
    assert keymap_names_for_context_mode("PAINT_GREASE_PENCIL", False) == (
        KEYMAPS_BY_CONTEXT_MODE["PAINT_GREASE_PENCIL"]
    )


def test_keymap_names_unknown_mode_falls_back_to_generic() -> None:
    assert keymap_names_for_context_mode("MODE_INEXISTANT") == GENERIC_KEYMAPS


def test_modes_schema_exposes_grease_pencil() -> None:
    schema = modes_schema()
    assert "PAINT_GREASE_PENCIL" in schema["modes"]
    assert schema["context_to_mode"]["PAINT_GREASE_PENCIL"] == "PAINT_GREASE_PENCIL"
    # brush_modes: identity since the switch to the ISO Blender vocabulary.
    assert schema["brush_modes"]["PAINT_GREASE_PENCIL"] == "PAINT_GREASE_PENCIL"
    assert set(schema["brush_modes"]) == set(PAINT_ATTR_BY_MODE)
