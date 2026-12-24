# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Convenience operators for debugging: (re)start / stop the server."""

from __future__ import annotations

import bpy

from .core.logging import get_logger

log = get_logger(__name__)


class BCB_OT_start_server(bpy.types.Operator):
    bl_idname = "bcb.start_server"
    bl_label = "BlueBerry: Start Server"
    bl_description = "Start (or restart) the WebSocket server"

    def execute(self, _context: bpy.types.Context) -> set[str]:
        from . import restart_server

        restart_server()
        self.report({"INFO"}, "BlueBerry server (re)started")
        return {"FINISHED"}


class BCB_OT_stop_server(bpy.types.Operator):
    bl_idname = "bcb.stop_server"
    bl_label = "BlueBerry: Stop Server"
    bl_description = "Stop the WebSocket server"

    def execute(self, _context: bpy.types.Context) -> set[str]:
        from . import stop_server

        stop_server()
        self.report({"INFO"}, "BlueBerry server stopped")
        return {"FINISHED"}


CLASSES = (BCB_OT_start_server, BCB_OT_stop_server)
