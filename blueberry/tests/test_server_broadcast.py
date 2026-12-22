# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests of the broadcast to several clients.

Each client has its own send task and a “last state”: a state identical to the
previous one is never sent again, and close publications are coalesced
(the client always receives the LAST state, never a stale one).
"""

from __future__ import annotations

import json
import socket
import time

from blueberry.tests._ws_client import connect, masked, messages, running
from blueberry.transport import ws_framing
from blueberry.transport.server import WebSocketTransport


def _watch(transport: WebSocketTransport, *clients: tuple[str, ...]) -> list[socket.socket]:
    """One connected client per list of paths, once the server knows all of them."""
    sockets = []
    for paths in clients:
        s = connect(transport.port)
        message = json.dumps({"type": "watch", "id": 1, "paths": paths}).encode()
        s.sendall(masked(ws_framing.OP_TEXT, message))
        got: list[dict] = []
        deadline = time.monotonic() + 1.0
        while not any(m["type"] == "result" for m in got):
            assert time.monotonic() < deadline, "watch not acknowledged"
            # One frame at a time: the buffer is dropped here.
            got += messages(s, bytearray(), time.monotonic() + 0.05)
        sockets.append(s)
    assert transport.client_count == len(clients)
    return sockets


def _states(s: socket.socket, seconds: float) -> list[dict]:
    return messages(s, bytearray(), time.monotonic() + seconds)


def test_identical_state_is_not_rebroadcast() -> None:
    with running() as transport:
        (s,) = _watch(transport, ("mode",))
        transport.publish({"mode": "OBJECT"})
        time.sleep(0.05)
        transport.publish({"mode": "OBJECT"})  # identical: nothing to send
        time.sleep(0.05)
        transport.publish({"mode": "SCULPT"})
        got = _states(s, 0.4)
        assert [(m["type"], m["seq"], m["values"]) for m in got] == [
            ("state", 0, {"mode": "OBJECT"}),
            ("changes", 1, {"mode": "SCULPT"}),  # no seq used up for nothing
        ]
        s.close()


def test_every_client_ends_on_the_latest_state() -> None:
    """#6: under a burst, each client receives the last state (coalescing, never stale)."""
    with running() as transport:
        clients = _watch(transport, ("frame",), ("frame",))
        for i in range(50):
            transport.publish({"frame": i})
        for s in clients:
            got = _states(s, 0.4)
            assert got and got[-1]["values"] == {"frame": 49}
            assert len(got) <= 50
            s.close()


def test_slow_client_does_not_block_others() -> None:
    """#7: a client that does not read does not delay the broadcast to the others."""
    with running() as transport:
        lazy, fast = _watch(transport, ("blob", "i"), ("i",))  # `lazy` no longer reads
        for i in range(20):
            transport.publish({"blob": str(i) * 200_000, "i": i})
        got = _states(fast, 0.5)
        assert got[-1]["values"] == {"i": 19}
        fast.close()
        lazy.close()


def test_changes_outside_the_watched_paths_are_not_sent() -> None:
    with running() as transport:
        (s,) = _watch(transport, ("mode",))
        for frame in range(10):  # animation playback, watched by another client
            transport.publish({"mode": "OBJECT", "frame": frame})
            time.sleep(0.01)
        assert [m["values"] for m in _states(s, 0.3)] == [{"mode": "OBJECT"}]
        s.close()
