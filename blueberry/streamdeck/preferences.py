# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Addon preferences of the Stream Deck build: the bridge's, plus the plugin settings."""

from __future__ import annotations

import bpy

from ..preferences import BridgeAddonPreferences


class StreamDeckAddonPreferences(BridgeAddonPreferences):
    plugin_install_profile: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Install the “Blender” profile",
        description=(
            "OpenDeck: copies the “Blender” profile (one page per mode) for each known Stream "
            "Deck, never overwriting an existing profile"
        ),
        default=True,
    )
    plugin_decks_off: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="Stream Decks without the Blender pages",
        description="Device ids, comma-separated (checkboxes of the installer)",
        default="",
    )
    plugin_pages_off: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="Pages left out",
        description="JSON, Stream Deck id -> page numbers (“Choose decks and pages”)",
        default="",
    )
    plugin_force_build: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Build from source",
        description=(
            "Build the Rust plugin on this computer instead of the prebuilt binary "
            "(installs Rust via rustup if missing). For developers"
        ),
        default=False,
    )
    plugin_source_dir: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="Plugin sources",
        description=(
            "Local folder of the BananaDeck repository to build. Empty: the sources are "
            "downloaded from GitHub"
        ),
        subtype="DIR_PATH",
        default="",
    )

    def draw(self, context: bpy.types.Context) -> None:
        from .. import updates_ui
        from . import first_install_ui
        from .installer.ui import draw_installer
        from .profiles_ui import draw_profiles

        layout = self.layout
        if self.draw_stood_down():
            return
        if first_install_ui.is_active(context):
            # First installation: the assistant takes the place of the settings until it is done.
            first_install_ui.draw(layout, context)
            return
        updates_ui.draw(layout, context)
        # At the top: it is the first thing an artist looks for after installing.
        draw_installer(layout, context)
        draw_profiles(layout, context)
        self.draw_settings()
