# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Network panel (N-panel, BlueBerry tab): WS + HTTP status, restart, stop.

Network-aware module (reads the transport state) — distinct from `ui/` which stays
self-contained (INV-UI-5). WebSocket and HTTP share the same listener.
"""

from __future__ import annotations

import bpy


class VIEW3D_PT_bcb_network(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "BlueBerry"
    bl_label = "Network"

    def draw(self, context: bpy.types.Context) -> None:
        from . import server_status

        status = server_status()
        active = bool(status["active"])
        host = status["host"]
        port = status["port"]
        clients = status["clients"]

        layout = self.layout

        header = layout.row()
        header.label(text=f"{host}:{port}")
        header.label(
            text="Online" if active else "Offline",
            icon="RADIOBUT_ON" if active else "RADIOBUT_OFF",
        )

        box = layout.box()
        on_icon, off_icon = "CHECKMARK", "X"

        ws_row = box.row()
        ws_row.label(text="WebSocket", icon=on_icon if active else off_icon)
        ws_row.label(text=f"{clients} client(s)" if active else "—")

        http_row = box.row()
        http_row.label(text="HTTP", icon=on_icon if active else off_icon)
        http_row.label(text="Ready" if active else "—")

        actions = layout.column(align=True)
        if active:
            actions.operator("bcb.start_server", text="Restart", icon="FILE_REFRESH")
            actions.operator("bcb.stop_server", text="Disable", icon="CANCEL")
        else:
            actions.operator("bcb.start_server", text="Start", icon="PLAY")
