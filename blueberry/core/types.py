# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-layer seams: what the bridge (main thread) sees of the transport. PURE.

NEVER imports bpy. The transport implements `Transport`; the engine
(bridge/engine.py) depends only on this Protocol, which makes it testable with a
fake transport.
"""

from __future__ import annotations

from typing import Any, Protocol

CommandResult = dict[str, Any]


class PendingCommand(Protocol):
    """Command received by the transport, to run on the main thread.

    `cancelled` becomes True if the client gave up (timeout): the engine then does
    NOT run it (an expired command must never act after the fact). The engine sets
    `started` just before running: from then on, the client waits for the real result.
    """

    op: str
    params: dict[str, Any]
    cancelled: bool
    started: bool

    def resolve(self, result: CommandResult) -> None:
        """Return the result to the client. THREAD: main (thread-safe)."""
        ...


class Transport(Protocol):
    """Network surface seen by the engine. All methods are THREAD-SAFE."""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def drain_commands(self) -> list[PendingCommand]:
        """Pending commands (non-blocking)."""
        ...

    def publish(self, values: dict[str, Any]) -> None:
        """Store the last values read of the observed paths."""
        ...

    def consume_refresh(self) -> bool:
        """True (once) if a client is waiting for a full state (connection, new watch)."""
        ...

    @property
    def watched_paths(self) -> frozenset[str]:
        """Union of the bpy paths observed by the clients."""
        ...

    @property
    def client_count(self) -> int: ...
