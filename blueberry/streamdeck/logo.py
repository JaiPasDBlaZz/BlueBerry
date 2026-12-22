# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""BananaDeck logo, as an icon for Blender's interface."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

FILE = Path(__file__).with_name("logo.png")

_previews: Any = None


def register() -> None:
    global _previews
    import bpy.utils.previews

    _previews = bpy.utils.previews.new()
    try:
        _previews.load("logo", str(FILE), "IMAGE")
    except (KeyError, OSError, RuntimeError) as exc:  # decoration only
        log.debug("logo not loaded: %s", exc)


def unregister() -> None:
    global _previews
    if _previews is None:
        return
    import bpy.utils.previews

    bpy.utils.previews.remove(_previews)
    _previews = None


def icon() -> int:
    """`icon_value` of the logo; 0 (no icon) if it is not loaded."""
    if _previews is None or "logo" not in _previews:
        return 0
    return int(_previews["logo"].icon_id)
