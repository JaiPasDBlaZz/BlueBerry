# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""First installation: is this the first time the add-on runs on this computer? No bpy.

A marker file is kept in Blender's configuration folder, which outlives an update or a
reinstallation of the add-on. Without the marker, a plugin that is already installed means the
add-on was used before the marker existed: it is an update too.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

MARKER = "first-install.json"
FOLDER = "bananadeck"


def marker_path(config: Path) -> Path:
    return config / FOLDER / MARKER


def is_first(config: Path, plugin_version: str | None) -> bool:
    """True when the first installation assistant should open by itself."""
    return not marker_path(config).exists() and not plugin_version


def mark(config: Path, version: str = "") -> None:
    """Remember that the first installation was offered. Never raises: it is only a comfort."""
    path = marker_path(config)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"version": version, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass
