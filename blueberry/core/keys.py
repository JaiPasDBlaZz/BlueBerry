# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Platform-dependent key labels. PURE, NEVER imports bpy.

Blender names the system key `oskey`: Super on Linux, Windows on Windows,
Command on macOS. Single source of the displayed label (overlay, `GET /keymap`, and thus
Stream Deck keys).
"""

from __future__ import annotations

import sys

_OS_KEY_LABELS = {"linux": "Super", "win32": "Win", "darwin": "Cmd"}
_OS_KEY_FALLBACK = "Super"  # other Unixes (BSD…): same convention as Linux


def os_key_label(platform: str | None = None) -> str:
    """System key label for `platform` (default: `sys.platform`)."""
    platform = sys.platform if platform is None else platform
    for prefix, label in _OS_KEY_LABELS.items():
        if platform.startswith(prefix):
            return label
    return _OS_KEY_FALLBACK
