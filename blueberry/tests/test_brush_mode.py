# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mode of a brush: its own flag, otherwise the flag of its asset metadata."""

from __future__ import annotations

from types import SimpleNamespace

from blueberry.context.brush_reader import _brush_mode


def test_mode_from_the_brush_flag() -> None:
    assert _brush_mode(SimpleNamespace(use_paint_sculpt=True)) == "SCULPT"


def test_mode_from_the_asset_metadata_when_the_brush_has_no_such_property() -> None:
    # Blender 5.0: a Grease Pencil sculpt brush has no `use_sculpt_grease_pencil` property.
    brush = SimpleNamespace(
        use_paint_sculpt=False,
        asset_data={"use_sculpt_grease_pencil": True, "gpencil_sculpt_brush_type": 5},
    )
    assert _brush_mode(brush) == "SCULPT_GREASE_PENCIL"
    weight = SimpleNamespace(asset_data={"use_weight_grease_pencil": 1})
    assert _brush_mode(weight) == "WEIGHT_GREASE_PENCIL"


def test_unknown_without_flag_or_metadata() -> None:
    assert _brush_mode(SimpleNamespace()) == "UNKNOWN"
    assert _brush_mode(SimpleNamespace(asset_data=None)) == "UNKNOWN"
    assert _brush_mode(SimpleNamespace(asset_data={})) == "UNKNOWN"
