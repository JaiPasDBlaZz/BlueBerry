# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests of the WebSocket heartbeat (real transport, raw sockets).

Regression: the server sent an application `ping` (JSON text message) that
no WS client answers — the Stream Deck plugin was cut off then reconnected
every ~21 s. The heartbeat must use the ping/pong control frames:
a client that answers pings (as the `ws` lib or a browser does on its own)
stays connected, a really silent client is closed.
"""

from __future__ import annotations

import time

from blueberry.tests._ws_client import connect, frames, masked, running
from blueberry.transport import ws_framing

_INTERVAL = 0.2  # sped-up heartbeat for the test


def test_heartbeat_sends_ws_ping_frames_and_keeps_responsive_client() -> None:
    with running(heartbeat_interval=_INTERVAL) as transport:
        s = connect(transport.port)
        buf = bytearray()
        pings = 0
        for frame in frames(s, buf, time.monotonic() + _INTERVAL * 6):
            if frame.opcode == ws_framing.OP_TEXT:
                assert b'"welcome"' in frame.payload, "no text application ping"
            assert frame.opcode != ws_framing.OP_CLOSE, "healthy client wrongly closed"
            if frame.opcode == ws_framing.OP_PING:
                pings += 1
                s.sendall(masked(ws_framing.OP_PONG, frame.payload))
        assert pings >= 4
        assert transport.client_count == 1
        s.close()


def test_heartbeat_closes_silent_client() -> None:
    with running(heartbeat_interval=_INTERVAL) as transport:
        s = connect(transport.port)
        buf = bytearray()
        opcodes = [f.opcode for f in frames(s, buf, time.monotonic() + _INTERVAL * 8)]
        assert ws_framing.OP_CLOSE in opcodes
        assert transport.client_count == 0
        s.close()


def test_server_answers_client_ping_with_same_payload() -> None:
    with running(heartbeat_interval=_INTERVAL) as transport:
        s = connect(transport.port)
        s.sendall(masked(ws_framing.OP_PING, b"hello"))
        buf = bytearray()
        pongs = [
            f
            for f in frames(s, buf, time.monotonic() + _INTERVAL / 2)
            if f.opcode == ws_framing.OP_PONG
        ]
        assert pongs and pongs[0].payload == b"hello"
        s.close()
