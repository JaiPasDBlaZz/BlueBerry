# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal WebSocket client (raw sockets) for the transport integration tests.

Starts a real WebSocketTransport (threaded asyncio), does the handshake, sends
masked client frames and iterates over the server frames. No external dependency.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import socket
import time
from collections.abc import Iterator
from typing import Any

from blueberry.core.config import BridgeConfig
from blueberry.transport import ws_framing
from blueberry.transport.server import WebSocketTransport


@contextlib.contextmanager
def running(**config: Any) -> Iterator[WebSocketTransport]:
    """Transport started on a free port (`transport.port`); `config` overrides BridgeConfig.

    Never a fixed port in the tests: several runs on the same machine would take it in turn.
    """
    transport = WebSocketTransport(BridgeConfig(host="127.0.0.1", port=0, **config))
    transport.start()
    deadline = time.monotonic() + 3.0
    while not transport.is_active:
        if time.monotonic() > deadline:
            raise RuntimeError("the transport did not become active")
        time.sleep(0.02)
    try:
        yield transport
    finally:
        transport.stop()


def connect(port: int, path: str = "/") -> socket.socket:
    """Open a WS connection (RFC 6455 handshake checked)."""
    s = socket.create_connection(("127.0.0.1", port), timeout=3)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    s.sendall(
        (
            f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
    )
    head = b""
    while b"\r\n\r\n" not in head:
        head += s.recv(1)
    assert b" 101 " in head.split(b"\r\n", 1)[0]
    return s


def masked(opcode: int, payload: bytes = b"") -> bytes:
    """Client frame (masked, RFC 6455 §5.3), payload < 64 KiB."""
    mask = os.urandom(4)
    body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    if len(payload) < 126:
        head = bytes([0x80 | opcode, 0x80 | len(payload)])
    else:
        head = bytes([0x80 | opcode, 0x80 | 126]) + len(payload).to_bytes(2, "big")
    return head + mask + body


def frames(s: socket.socket, buf: bytearray, until: float) -> Iterator[ws_framing.Frame]:
    """Iterate over the server frames until `until` (monotonic) or the socket closes."""
    while time.monotonic() < until:
        decoded = ws_framing.decode_frame(bytes(buf))
        if decoded is not None:
            frame, consumed = decoded
            del buf[:consumed]
            yield frame
            continue
        s.settimeout(max(0.01, until - time.monotonic()))
        try:
            chunk = s.recv(4096)
        except TimeoutError:
            return
        if not chunk:
            return
        buf.extend(chunk)


def messages(s: socket.socket, buf: bytearray, until: float) -> list[dict[str, Any]]:
    """JSON messages (text frames) received until `until`."""
    return [
        json.loads(f.payload.decode("utf-8"))
        for f in frames(s, buf, until)
        if f.opcode == ws_framing.OP_TEXT
    ]
