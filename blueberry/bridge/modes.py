# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mode schema exposed to the client (GET /modes). NEVER imports bpy.

The static tables live in `core/modes.py` (pure layer, shared with
`context/` and `ui/`); this module only re-exports them for the handlers and
assembles the schema sent to the client. Carries no ops/props allowlist:
control is total through the generic operator.run / property.set.
"""

from __future__ import annotations

from typing import Any

from ..core.modes import (
    CONTEXT_TO_MODE_SET,
    MODE_SET_TO_CONTEXT,
    PAINT_ATTR_BY_MODE,
)

__all__ = [
    "CONTEXT_TO_MODE_SET",
    "MODE_SET_TO_CONTEXT",
    "PAINT_ATTR_BY_MODE",
    "modes_schema",
]


def modes_schema() -> dict[str, Any]:
    """Mode metadata for the client (GET /modes). Static, no bpy.

    - modes: mode_set vocabulary (funnel tabs / dropdown)
    - context_to_mode: bpy.context.mode -> command mode (sync on the live mode)
    - brush_modes: brush-carrying modes -> `mode` value of GET /brushes.
      Since the switch to the ISO Blender vocabulary, this is the identity: a brush
      carries the identifier of the object mode that owns it (PAINT_GREASE_PENCIL…).
      The key is kept so the client keeps a single source of truth on
      “does this mode carry brushes?”.
    """
    return {
        "modes": sorted(MODE_SET_TO_CONTEXT),
        "context_to_mode": dict(CONTEXT_TO_MODE_SET),
        "brush_modes": {mode: mode for mode in sorted(PAINT_ATTR_BY_MODE)},
    }
