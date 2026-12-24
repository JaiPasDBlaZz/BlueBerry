# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Two add-ons that hold this bridge, enabled at the same time. PURE, NEVER imports bpy.

The bridge comes in several extensions: BlueBerry (id `blueberry`, the bridge alone), and the
add-ons built on it, which hold the same bridge with their own `integration/` sub-package
(`core/integration.py`). They are listed below. Blender lets several be enabled, and the same
extension be installed from two repositories: two servers on the same port, the same
operators registered twice. Only one may run. The others stand down: they register their
preferences alone, which say why.

An add-on never disables another one. The one that must run asks a running one to stand down
(`stand_down`, a function of the root package); one that is too old to know that function keeps
running, and this add-on stands down instead.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

BLUEBERRY = "blueberry"
BANANADECK = "bananadeck"
OLD_ID = "blender_context_bridge"  # the id until the add-on was named BlueBerry
NAMES = {BLUEBERRY: "BlueBerry", BANANADECK: "BananaDeck", OLD_ID: "Blender Context Bridge"}
# An add-on built on the bridge holds everything BlueBerry does: it is the one that runs.
_RANK = {BLUEBERRY: 1, BANANADECK: 2}


def addon_id(module: str) -> str:
    """`bl_ext.<repository>.blueberry` or `blueberry` -> `blueberry`."""
    return module.rsplit(".", 1)[-1]


def label(module: str) -> str:
    """“BananaDeck (bl_ext.user_default.bananadeck)”, for a message."""
    return f"{NAMES.get(addon_id(module), module)} ({module})"


@dataclass(frozen=True, slots=True)
class Verdict:
    reason: str | None = None  # why this add-on stands down; None: it runs
    ask: tuple[Callable[[str], None], ...] = field(default=())  # running ones that must stop


def _wins(own: tuple[int, str], other: tuple[int, str]) -> bool:
    """The higher rank runs; the same extension from two repositories: the first name."""
    return own[0] > other[0] or (own[0] == other[0] and own[1] < other[1])


def settle(
    current: str, full: bool, enabled: Iterable[str], loaded: Mapping[str, Any]
) -> Verdict:
    """Whether the add-on `current` runs, next to the other enabled add-ons.

    `full`: this add-on holds an integration (it is not BlueBerry). `loaded`: the imported modules
    (`sys.modules`), where a running add-on is found.
    """
    own = (_RANK[BANANADECK if full else BLUEBERRY], current)
    ask: list[Callable[[str], None]] = []
    for module in sorted(enabled):
        other_id = addon_id(module)
        if module == current or other_id not in NAMES:
            continue
        if other_id == OLD_ID:
            return Verdict(
                f"{label(module)} is an old version of this add-on and is still enabled. "
                "Remove it, then enable this add-on again"
            )
        if not _wins(own, (_RANK[other_id], module)):
            return Verdict(
                f"{label(module)} is enabled and already holds this bridge. Disable one of "
                "the two, then enable the other again"
            )
        running = loaded.get(module)
        if running is None:
            continue  # not started yet: it will stand down by itself
        stand_down = getattr(running, "stand_down", None)
        if not callable(stand_down):
            return Verdict(
                f"{label(module)} is running and too old to make room. Remove it, then "
                "enable this add-on again"
            )
        ask.append(stand_down)
    return Verdict(None, tuple(ask))
