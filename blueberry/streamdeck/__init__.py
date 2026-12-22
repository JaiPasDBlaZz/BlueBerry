# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stream Deck integration: installer, embedded plugin, “Add to deck” menus. OPTIONAL.

The vanilla build ships without this folder: nothing outside it may import it, except
through `core.variant.load_streamdeck()`. This file is the whole interface seen by the
rest of the addon. Imports that touch bpy are done inside the functions.

The release also puts the `.streamDeckPlugin` package in this folder.
"""

from __future__ import annotations


def preferences_class() -> type:
    """Addon preferences with the Stream Deck settings, replaces the bridge's own."""
    from .preferences import StreamDeckAddonPreferences

    return StreamDeckAddonPreferences


def classes() -> tuple[type, ...]:
    from . import deck_add, deck_pages_ui, first_install_ui, pages_ui, profiles_ui, updates_ui
    from .installer import ui as installer_ui

    return (
        *updates_ui.CLASSES,
        *deck_add.CLASSES, *installer_ui.CLASSES, *profiles_ui.CLASSES, *pages_ui.CLASSES,
        *deck_pages_ui.CLASSES, *first_install_ui.CLASSES,
    )


def register() -> None:
    """Add the “Add to deck” menu entries (classes already registered), and offer the first
    installation the first time."""
    from . import deck_add, deck_pages_ui, first_install_ui, logo

    logo.register()
    deck_add.register_menu()
    first_install_ui.register()
    deck_pages_ui.schedule_first_run()


def unregister() -> None:
    from . import deck_add, deck_pages_ui, first_install_ui, logo

    deck_pages_ui.cancel_first_run()
    first_install_ui.unregister()
    deck_add.unregister_menu()
    logo.unregister()
