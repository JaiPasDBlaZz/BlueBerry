# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Server startup: IPv4 fallback and exact log messages (#12).

`localhost` may resolve to `::1` AND `127.0.0.1`. If binding `localhost` fails
for an address reason (and not a port one), the server must fall back to
`127.0.0.1` instead of not starting, and the log must no longer report
“port in use” when that is not the case. (asyncio already absorbs a `::1` in
EADDRNOTAVAIL on its own; here the failure is simulated on the whole call to test the safety net.)
"""

from __future__ import annotations

import asyncio
import errno
import logging
import socket
import time
from collections.abc import Iterator
from typing import Any

import pytest

from blueberry.core.config import BridgeConfig
from blueberry.tests._ws_client import connect
from blueberry.transport import server as server_mod
from blueberry.transport.server import WebSocketTransport


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@pytest.fixture
def records() -> Iterator[_Records]:
    """Captures the server logs, even if the root logger does not propagate."""
    handler = _Records()
    server_mod.log.addHandler(handler)
    previous = server_mod.log.level
    server_mod.log.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        server_mod.log.removeHandler(handler)
        server_mod.log.setLevel(previous)


def _fail_bind_on(monkeypatch: pytest.MonkeyPatch, failing_host: str, code: int) -> list[str]:
    """Simulates an impossible bind on `failing_host`; returns the hosts tried."""
    real_start_server = asyncio.start_server
    attempts: list[str] = []

    async def fake_start_server(cb: Any, host: str, port: int, **kw: Any) -> asyncio.Server:
        attempts.append(host)
        if host == failing_host:
            raise OSError(code, f"error while attempting to bind on address ('::1', {port})")
        return await real_start_server(cb, host, port, **kw)

    monkeypatch.setattr(server_mod.asyncio, "start_server", fake_start_server)
    return attempts


def _start(host: str, port: int = 0) -> WebSocketTransport:
    transport = WebSocketTransport(BridgeConfig(host=host, port=port))
    transport.start()
    deadline = time.monotonic() + 3.0
    while not transport.is_active and transport._thread.is_alive():  # noqa: SLF001
        if time.monotonic() > deadline:
            break
        time.sleep(0.02)
    return transport


def test_localhost_falls_back_to_ipv4_when_ipv6_unavailable(
    monkeypatch: pytest.MonkeyPatch, records: _Records
) -> None:
    attempts = _fail_bind_on(monkeypatch, "localhost", errno.EADDRNOTAVAIL)
    transport = _start("localhost")
    try:
        assert transport.is_active, "the server must start via the 127.0.0.1 fallback"
        assert attempts == ["localhost", "127.0.0.1"]
        # The client that targeted localhost falls back to 127.0.0.1: the WS works.
        port = transport.port
        connect(port).close()
    finally:
        transport.stop()
    assert any(
        m.startswith("address localhost:0 unavailable (")
        and m.endswith("IPv6 disabled? falling back to 127.0.0.1:0")
        for m in records.messages
    ), records.messages
    assert (
        f"WS server started on ws://127.0.0.1:{port} "
        f"(IPv4 fallback, reachable via ws://localhost:{port})"
    ) in records.messages
    assert not any("port in use" in m for m in records.messages)


def test_port_in_use_is_reported_as_such(records: _Records) -> None:
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    port = blocker.getsockname()[1]
    blocker.listen()
    try:
        transport = _start("127.0.0.1", port)
        try:
            assert not transport.is_active
        finally:
            transport.stop()
    finally:
        blocker.close()
    assert any(
        m.startswith(f"port in use on 127.0.0.1:{port} (")
        and m.endswith(") — server not started")
        for m in records.messages
    ), records.messages


def test_unavailable_explicit_address_does_not_fall_back(
    monkeypatch: pytest.MonkeyPatch, records: _Records
) -> None:
    """Only `localhost` falls back: an explicit IP is the user's choice."""
    attempts = _fail_bind_on(monkeypatch, "::1", errno.EADDRNOTAVAIL)
    transport = _start("::1")
    try:
        assert not transport.is_active
    finally:
        transport.stop()
    assert attempts == ["::1"]
    assert any(
        m.startswith("address unavailable on ::1:0 (")
        and m.endswith(") — server not started")
        for m in records.messages
    ), records.messages


def test_fallback_reports_port_in_use(
    monkeypatch: pytest.MonkeyPatch, records: _Records
) -> None:
    """Fallback attempted but 127.0.0.1 is taken: the log says “port in use”, nothing else."""
    _fail_bind_on(monkeypatch, "localhost", errno.EAFNOSUPPORT)
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    port = blocker.getsockname()[1]
    blocker.listen()
    try:
        transport = _start("localhost", port)
        try:
            assert not transport.is_active
        finally:
            transport.stop()
    finally:
        blocker.close()
    assert any(m.startswith(f"port in use on 127.0.0.1:{port} (") for m in records.messages)


def test_stop_right_after_start_leaves_nothing_running() -> None:
    for _ in range(30):
        transport = WebSocketTransport(BridgeConfig(host="127.0.0.1", port=0))
        transport.start()
        thread = transport._thread  # noqa: SLF001
        transport.stop()
        assert thread is not None
        thread.join(timeout=3)
        assert not thread.is_alive()
