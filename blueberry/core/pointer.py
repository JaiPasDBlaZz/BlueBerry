# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""View hovered by the mouse: written by the capture modal, read by the bridge. PURE.

NEVER imports bpy. Blender sends shortcuts to the area UNDER THE MOUSE: so it is
that one, and not an “active area”, that tells which view the user is working in.
Only the capture modal (ui/input_overlay) receives mouse moves: it writes
the hovered view here; the engine (bridge/engine) subscribes to changes to
broadcast the context right away, and reads the state to target the right area when it
runs a shortcut from another view. `ui/` and `bridge/` thus stay decoupled.

THREAD: main only (modal, Blender timers and handlers).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class HoveredArea:
    """Area under the mouse. The pointers (`as_pointer()`) find the exact area."""

    ui_type: str  # Area.ui_type, ex. "ShaderNodeTree"
    area_type: str  # Area.type, ex. "NODE_EDITOR"
    window_ptr: int
    area_ptr: int
    # Mouse position (window coordinates): finds the area under the mouse
    # when the recorded area has disappeared (workspace change).
    x: int = 0
    y: int = 0


_hovered: HoveredArea | None = None
_listeners: list[Callable[[], None]] = []


def hovered() -> HoveredArea | None:
    """Last known hovered view (None until the mouse has moved)."""
    return _hovered


def set_hovered(area: HoveredArea) -> None:
    """Record the hovered area; notify subscribers if the VIEW changed."""
    global _hovered
    previous = _hovered
    _hovered = area
    if previous is None or previous.ui_type != area.ui_type:
        for listener in list(_listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001 - a subscriber never breaks the capture
                log.exception("view change subscriber failed")


def subscribe(listener: Callable[[], None]) -> Callable[[], None]:
    """Subscribe `listener` to view changes; return the unsubscribe function."""
    _listeners.append(listener)

    def _unsubscribe() -> None:
        if listener in _listeners:
            _listeners.remove(listener)

    return _unsubscribe


def reset() -> None:
    """Forget the hovered area (file reload: areas are recreated)."""
    global _hovered
    _hovered = None
