# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Addon preferences. Single source of truth for the user config."""

from __future__ import annotations

import bpy

from .core.config import BridgeConfig

_LOG_LEVELS = [
    ("DEBUG", "Debug", "Full flow detail"),
    ("INFO", "Info", "Life cycle (default)"),
    ("WARNING", "Warning", "Warnings only"),
    ("ERROR", "Error", "Errors only"),
]


def _allow_scripts_changed(prefs: BridgeAddonPreferences, _context: bpy.types.Context) -> None:
    from . import allow_scripts

    allow_scripts(prefs.allow_scripts)


class BridgeAddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    host: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="Host",
        default="localhost",
    )
    port: bpy.props.IntProperty(  # type: ignore[valid-type]
        name="Port",
        default=17112,
        min=1,
        max=65535,
    )
    log_level: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Log Level",
        items=_LOG_LEVELS,
        default="INFO",
    )
    command_auto_mode: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Mode auto-switch (commands)",
        description=(
            "Automatically switch Blender to the mode required by a command "
            "(e.g. SCULPT) before running it. Otherwise, refused with 409 if wrong mode."
        ),
        default=True,
    )
    allow_scripts: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Allow clients to run scripts",
        description=(
            "Let a connected client (a Stream Deck key, a program) run a Python file that is "
            "on this computer. A script can do anything on your computer: only turn this on "
            "if you trust the programs that drive Blender"
        ),
        default=False,
        update=_allow_scripts_changed,
    )
    allowed_origins: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="Allowed web origins",
        description=(
            "Web pages allowed to drive Blender through the bridge, comma-separated "
            "(e.g. http://localhost:5173 for the test web client). Empty: every web "
            "page is refused. Programs other than browsers are not affected. "
            "Takes effect when the server restarts"
        ),
        default=", ".join(BridgeConfig().allowed_origins),  # instance: slotted dataclass
    )

    def draw_stood_down(self) -> bool:
        """Say why the add-on does nothing, if it stands down for another one."""
        import textwrap

        from . import stood_down_reason

        reason = stood_down_reason()
        if reason is None:
            return False
        box = self.layout.box()
        box.label(text="This add-on is not running", icon="ERROR")
        for line in textwrap.wrap(reason, 80):
            box.label(text=line)
        return True

    def draw(self, context: bpy.types.Context) -> None:
        from . import updates_ui

        if self.draw_stood_down():
            return
        updates_ui.draw(self.layout, context)
        self.draw_settings()

    def draw_settings(self) -> None:
        """The settings of the bridge, under whatever a variant draws first."""
        self.layout.prop(self, "allow_scripts")
        col = self.layout.column(heading="Advanced")
        col.prop(self, "host")
        col.prop(self, "port")
        col.prop(self, "log_level")
        col.prop(self, "command_auto_mode")
        col.prop(self, "allowed_origins")


def read_config() -> BridgeConfig:
    """Read the preferences and return an immutable BridgeConfig.

    The only place that reads AddonPreferences. Falls back to the defaults if the
    preferences are not available.
    """
    addon = bpy.context.preferences.addons.get(__package__)
    if addon is None:
        return BridgeConfig()
    prefs = addon.preferences
    return BridgeConfig(
        host=prefs.host,
        port=prefs.port,
        log_level=prefs.log_level,
        command_auto_mode=prefs.command_auto_mode,
        allow_scripts=prefs.allow_scripts,
        allowed_origins=tuple(o.strip() for o in prefs.allowed_origins.split(",") if o.strip()),
    )
