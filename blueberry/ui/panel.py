# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""N-panel sidebar (BlueBerry tab): enable/disable the overlay + status."""

from __future__ import annotations

import bpy

from ..ui import input_overlay


class VIEW3D_PT_input_overlay(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "BlueBerry"
    bl_label = "Input Overlay"

    def draw(self, _context: bpy.types.Context) -> None:
        layout = self.layout

        enabled = input_overlay.is_enabled()
        layout.operator(
            "bcb.toggle_overlay",
            text="Disable" if enabled else "Enable",
            icon="HIDE_OFF" if enabled else "HIDE_ON",
        )

        row = layout.row()
        row.label(text="Status:")
        if input_overlay.is_running() and enabled:
            row.label(text="Active", icon="CHECKMARK")
        else:
            row.label(text="Inactive", icon="RADIOBUT_OFF")
