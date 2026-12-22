# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Immutable bridge configuration. NEVER imports bpy."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BridgeConfig:
    """Bridge configuration, injected everywhere. Immutable value object.

    Built only once by `preferences.read_config()`.
    """

    host: str = "localhost"
    port: int = 17112
    heartbeat_interval: float = 10.0  # seconds between two WS pings
    # Single engine loop (bridge/engine.py). An idle tick costs a few µs
    # (empty queue, clean flag): we can spin fast as soon as a client is there.
    # An idle tick costs ~0.5 µs (measured): 4 ms costs nothing and Blender's loop
    # (which sleeps ~5 ms without events) becomes the real limit.
    tick_active: float = 0.004  # client connected or recent command
    tick_idle: float = 0.1  # nobody: a first client waits at most 100 ms
    # Safety net: re-read even without events (hovered view, values that msgbus does
    # not report). A full read costs ~0.15 ms (measured, 300 objects).
    safety_poll_interval: float = 0.25
    # Floor between two event-triggered reads (depsgraph bursts
    # of a sculpt stroke); a command re-reads immediately.
    min_event_read_interval: float = 1 / 60
    log_level: str = "INFO"
    command_auto_mode: bool = True      # mode auto-switch for commands
    # A client may have Blender run a Python file (script.run). Off until the user allows it.
    allow_scripts: bool = False
    # Web origins allowed to talk to the bridge (see transport/security.py). Any other
    # web page is refused; the Stream Deck plugin sends no Origin (not affected).
    # Empty by default: no web page can use the bridge until the user names its origin.
    allowed_origins: tuple[str, ...] = ()
