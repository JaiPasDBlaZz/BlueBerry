# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Message types added to the server (`handle`) and requests sent to a client (`request`)."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

import pytest

from blueberry.core.config import BridgeConfig
from blueberry.tests._ws_client import connect, masked, messages
from blueberry.transport import ws_framing
from blueberry.transport.http_routes import error
from blueberry.transport.server import WebSocketTransport


def _send(s, message: dict) -> None:
    s.sendall(masked(ws_framing.OP_TEXT, json.dumps(message).encode()))


def _until(s, buf: bytearray, predicate, timeout: float = 1.0) -> list[dict]:
    got: list[dict] = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        got += messages(s, buf, min(deadline, time.monotonic() + 0.05))
        if predicate(got):
            return got
    raise AssertionError(f"condition never met: {got}")


def _wait(predicate, timeout: float = 1.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition never met")
        time.sleep(0.01)


def _in_thread(fn):  # noqa: ANN001, ANN202
    """`fn()` on another thread (Blender's “main thread”); .result() waits."""
    box: dict = {}
    thread = threading.Thread(target=lambda: box.setdefault("r", fn()))
    thread.start()

    class _R:
        @staticmethod
        def result() -> dict:
            thread.join(5)
            return box["r"]

    return _R


class _Hello:
    """A message type of its own: the clients that said `hello`, and what they said."""

    def __init__(self) -> None:
        self.said: dict[Any, str] = {}

    def on_hello(self, client: Any, message: dict[str, Any]) -> dict[str, Any]:
        name = message.get("name")
        if not isinstance(name, str):
            return error(400, "name: text expected")
        if name == "boom":
            raise RuntimeError("boom")
        self.said[client] = name
        return {"status": "ok", "code": 200, "result": {"hello": name}}

    def pick(self) -> tuple[Any, dict[str, Any]]:
        return next(iter(self.said), None), error(503, "nobody said hello")


def _running(hello: _Hello) -> WebSocketTransport:
    transport = WebSocketTransport(BridgeConfig(host="127.0.0.1", port=0))
    transport.handle("hello", hello.on_hello, on_disconnect=lambda c: hello.said.pop(c, None))
    transport.start()
    _wait(lambda: transport.is_active, 3.0)
    return transport


def test_the_types_of_the_bridge_cannot_be_replaced() -> None:
    transport = WebSocketTransport(BridgeConfig(host="127.0.0.1", port=0))
    for kind in ("watch", "command", "result"):
        with pytest.raises(ValueError):
            transport.handle(kind, lambda client, message: {})


def test_an_added_type_is_answered_and_its_client_can_be_asked() -> None:
    hello = _Hello()
    transport = _running(hello)
    try:
        assert transport.request("ping", hello.pick, {}) == {
            "op": "ping", "status": "error", "code": 503, "error": "nobody said hello",
        }
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "hello", "id": 1, "name": "a"})
        got = _until(s, buf, lambda m: any(x["type"] == "result" for x in m))
        assert got[-1] == {"type": "result", "id": 1, "op": "hello", "status": "ok",
                           "code": 200, "result": {"hello": "a"}}

        pending = _in_thread(lambda: transport.request("ping", hello.pick, {"n": 3}))
        got = _until(s, buf, lambda m: any(x["type"] == "ping" for x in m))
        sent = next(x for x in got if x["type"] == "ping")
        assert sent["n"] == 3
        _send(s, {"type": "result", "id": sent["id"], "status": "ok", "code": 200,
                  "result": {"pong": 3}})
        assert pending.result() == {"op": "ping", "status": "ok", "code": 200,
                                    "result": {"pong": 3}}

        assert transport.request("ping", hello.pick, {}, timeout=0.2)["code"] == 504
        s.close()
        _wait(lambda: hello.said == {})
    finally:
        transport.stop()


def test_a_refused_or_failing_message_gets_an_error_and_the_server_goes_on() -> None:
    hello = _Hello()
    transport = _running(hello)
    try:
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "hello", "id": 7, "name": 3})
        got = _until(s, buf, lambda m: any(x["type"] == "result" for x in m))
        assert got[-1]["code"] == 400 and got[-1]["op"] == "hello"
        _send(s, {"type": "hello", "id": 8, "name": "boom"})
        got = _until(s, buf, lambda m: any(x.get("id") == 8 for x in m))
        assert got[-1]["code"] == 500
        _send(s, {"type": "nope", "id": 9})
        got = _until(s, buf, lambda m: any(x.get("id") == 9 for x in m))
        assert got[-1]["type"] == "error" and "hello" in got[-1]["error"]
        assert hello.said == {}
        s.close()
    finally:
        transport.stop()


def test_a_client_that_leaves_ends_the_request_at_once() -> None:
    hello = _Hello()
    transport = _running(hello)
    try:
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "hello", "id": 1, "name": "a"})
        _wait(lambda: len(hello.said) == 1)
        pending = _in_thread(lambda: transport.request("ping", hello.pick, {}, timeout=3.0))
        _until(s, buf, lambda m: any(x["type"] == "ping" for x in m))
        started = time.monotonic()
        s.close()
        assert pending.result()["code"] == 503
        assert time.monotonic() - started < 2.0
    finally:
        transport.stop()


def test_without_a_server_a_request_is_an_error_not_an_exception() -> None:
    transport = WebSocketTransport(BridgeConfig(host="127.0.0.1", port=0))
    assert transport.request("ping", lambda: (None, {}), {})["code"] == 503
