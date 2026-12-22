# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests of the HTTP server: POST /command and REST routes.

Starts a real WebSocketTransport (threaded asyncio) and talks over raw sockets.
A drain thread simulates the bridge (Blender main thread) by running the
commands through a fake executor — the server never touches bpy.
"""

from __future__ import annotations

import base64
import contextlib
import http.client
import json
import pathlib
import socket
import sys
import threading
import time
import types
from collections.abc import Callable, Iterator

import pytest

from blueberry.bridge.commands import CommandExecutor
from blueberry.context import brush_reader
from blueberry.core.config import BridgeConfig
from blueberry.transport import server as server_mod
from blueberry.transport.protocol import API_VERSION
from blueberry.transport.server import WebSocketTransport


def _wait_active(transport: WebSocketTransport, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if transport.is_active:
            return
        time.sleep(0.02)
    raise RuntimeError("the transport did not become active")


@contextlib.contextmanager
def _running(
    drain_with: Callable[[str, dict], dict] | None = None,
    allowed_origins: tuple[str, ...] = (),
) -> Iterator[WebSocketTransport]:
    """Start the transport; if `drain_with` is given, a thread drains and resolves."""
    transport = WebSocketTransport(
        BridgeConfig(host="127.0.0.1", port=0, allowed_origins=allowed_origins)
    )
    transport.start()
    _wait_active(transport)
    stop = threading.Event()

    def _pump() -> None:
        while not stop.is_set():
            for pending in transport.drain_commands():
                pending.resolve(drain_with(pending.op, pending.params))
            time.sleep(0.01)

    pump: threading.Thread | None = None
    if drain_with is not None:
        pump = threading.Thread(target=_pump, daemon=True)
        pump.start()
    try:
        yield transport
    finally:
        stop.set()
        if pump is not None:
            pump.join(timeout=2)
        transport.stop()


def _http(
    transport: WebSocketTransport,
    method: str,
    path: str,
    body: str | None = None,
    extra_headers: dict[str, str] | None = None,
    content_type: str = "application/json",
) -> tuple[str, dict | None]:
    status, _headers, parsed = _http_full(
        transport, method, path, body, extra_headers, content_type
    )
    return status, parsed


def _http_full(
    transport: WebSocketTransport,
    method: str,
    path: str,
    body: str | None = None,
    extra_headers: dict[str, str] | None = None,
    content_type: str = "application/json",
) -> tuple[str, str, dict | None]:
    """Raw request; returns (status line, raw headers, JSON body)."""
    s = socket.create_connection(("127.0.0.1", transport.port), timeout=3)
    payload = (body or "").encode("utf-8")
    headers = {"Host": f"127.0.0.1:{transport.port}", **(extra_headers or {})}
    head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
    if body is not None:
        head += f"Content-Type: {content_type}\r\nContent-Length: {len(payload)}\r\n"
    head += "Connection: close\r\n\r\n"
    s.sendall(head.encode("ascii") + payload)
    buf = b""
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        buf += chunk
    s.close()
    raw_head, _, raw_body = buf.partition(b"\r\n\r\n")
    status_line = raw_head.split(b"\r\n")[0].decode()
    parsed = json.loads(raw_body) if raw_body.strip() else None
    return status_line, raw_head.decode("iso-8859-1"), parsed


def test_post_command_happy_path() -> None:
    def fake_exec(op: str, params: dict) -> dict:
        return {"status": "ok", "code": 200, "op": op, "result": {"echo": params}}

    with _running(drain_with=fake_exec) as transport:
        status, body = _http(
            transport, "POST", "/command", json.dumps({"op": "brush.activate", "params": {"a": 1}})
        )
    assert status == "HTTP/1.1 200 OK"
    assert body == {
        "status": "ok",
        "code": 200,
        "op": "brush.activate",
        "result": {"echo": {"a": 1}},
        "api_version": API_VERSION,
    }


def test_post_command_mode_conflict_maps_to_409() -> None:
    def fake_exec(op: str, params: dict) -> dict:
        return {"status": "error", "code": 409, "op": op, "error": "wrong mode"}

    with _running(drain_with=fake_exec) as transport:
        status, body = _http(transport, "POST", "/command", json.dumps({"op": "brush.activate"}))
    assert status == "HTTP/1.1 409 Conflict"
    assert body is not None and body["code"] == 409


def test_post_command_malformed_json_400() -> None:
    with _running() as transport:  # no drain needed: rejected before the queue
        status, body = _http(transport, "POST", "/command", "{not json")
    assert status == "HTTP/1.1 400 Bad Request"
    assert body is not None and body["status"] == "error"


def test_post_command_missing_op_400() -> None:
    with _running() as transport:
        status, body = _http(transport, "POST", "/command", json.dumps({"params": {}}))
    assert status == "HTTP/1.1 400 Bad Request"
    assert body is not None and "op" in body["error"]


def test_post_command_timeout_503(monkeypatch: pytest.MonkeyPatch) -> None:
    # Nobody drains -> the Future is never resolved -> timeout -> 503.
    monkeypatch.setattr(server_mod, "_COMMAND_TIMEOUT", 0.3)
    with _running() as transport:
        status, body = _http(transport, "POST", "/command", json.dumps({"op": "brush.activate"}))
    assert status == "HTTP/1.1 503 Service Unavailable"
    assert body is not None and body["status"] == "error"


def test_options_allows_post() -> None:
    config = BridgeConfig(host="127.0.0.1", port=0, allowed_origins=("http://localhost:5173",))
    transport = WebSocketTransport(config)
    transport.start()
    _wait_active(transport)
    try:
        s = socket.create_connection(("127.0.0.1", transport.port), timeout=3)
        s.sendall(
            b"OPTIONS /command HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Origin: http://localhost:5173\r\nConnection: close\r\n\r\n"
        )
        raw = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            raw += chunk
        s.close()
    finally:
        transport.stop()
    assert b"POST" in raw
    assert b"Access-Control-Allow-Methods" in raw
    # The allowlisted origin is sent back as is, never `*`.
    assert b"Access-Control-Allow-Origin: http://localhost:5173" in raw
    assert b"Access-Control-Allow-Origin: *" not in raw


def test_get_modes_returns_injected_schema() -> None:
    schema = {"modes": ["OBJECT", "SCULPT"], "context_to_mode": {"SCULPT": "SCULPT"}}
    transport = WebSocketTransport(
        BridgeConfig(host="127.0.0.1", port=0), modes_schema=schema
    )
    transport.start()
    _wait_active(transport)
    try:
        status, body = _http(transport, "GET", "/modes")
    finally:
        transport.stop()
    assert status == "HTTP/1.1 200 OK"
    assert body is not None and body["op"] == "query.modes"
    assert body["result"] == schema


def test_get_modes_empty_when_no_schema() -> None:
    transport = WebSocketTransport(BridgeConfig(host="127.0.0.1", port=0))
    transport.start()
    _wait_active(transport)
    try:
        status, body = _http(transport, "GET", "/modes")
    finally:
        transport.stop()
    assert status == "HTTP/1.1 200 OK"
    assert body is not None and body["result"] == {}


def test_live_routes_run_their_op_on_the_main_thread() -> None:
    """/objects and /brushes are live ops (no more copy in a snapshot)."""
    seen: list[tuple[str, dict]] = []

    def fake_exec(op: str, params: dict) -> dict:
        seen.append((op, params))
        return {"status": "ok", "code": 200, "op": op, "result": {"count": 0}}

    with _running(drain_with=fake_exec) as transport:
        assert _http(transport, "GET", "/objects")[0] == "HTTP/1.1 200 OK"
        assert _http(transport, "GET", "/brushes")[0] == "HTTP/1.1 200 OK"
        status, body = _http(transport, "GET", "/paths?paths=mode,%20scene.frame_current,")
    assert status == "HTTP/1.1 200 OK"
    assert body is not None and body["op"] == "query.paths"
    assert seen == [
        ("query.objects", {}),
        ("query.brushes", {}),
        ("query.paths", {"paths": ["mode", "scene.frame_current"]}),
    ]


def test_unknown_route_404() -> None:
    with _running() as transport:
        status, body = _http(transport, "GET", "/context")  # removed with protocol 1.2
    assert status == "HTTP/1.1 404 Not Found"
    assert body is not None and body["code"] == 404


def test_post_command_wrong_content_type_415() -> None:
    with _running() as transport:
        status, _ = _http(transport, "POST", "/command", "{}", content_type="text/plain")
    assert status == "HTTP/1.1 415 Unsupported Media Type"


def test_keep_alive_serves_several_requests_on_one_socket() -> None:
    with _running() as transport:
        s = socket.create_connection(("127.0.0.1", transport.port), timeout=3)
        f = s.makefile("rb")
        for _ in range(3):
            s.sendall(f"GET /modes HTTP/1.1\r\nHost: 127.0.0.1:{transport.port}\r\n\r\n".encode())
            assert f.readline().startswith(b"HTTP/1.1 200")
            length = 0
            while (line := f.readline()) not in (b"\r\n", b""):
                name, _, value = line.decode().partition(":")
                if name.lower() == "content-length":
                    length = int(value)
            assert json.loads(f.read(length))["op"] == "query.modes"
        s.close()


def test_expired_command_is_never_executed(monkeypatch: pytest.MonkeyPatch) -> None:
    """#5: an expired command (503 returned) is marked cancelled before being drained."""
    monkeypatch.setattr(server_mod, "_COMMAND_TIMEOUT", 0.2)
    with _running() as transport:
        status, _ = _http(transport, "POST", "/command", json.dumps({"op": "brush.activate"}))
        assert status == "HTTP/1.1 503 Service Unavailable"
        drained = transport.drain_commands()
    assert len(drained) == 1 and drained[0].cancelled


def test_started_command_is_not_timed_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """A long script: once started, the client waits for the real result."""
    monkeypatch.setattr(server_mod, "_COMMAND_TIMEOUT", 0.2)
    with _running() as transport:

        def run_slowly() -> None:
            while not (drained := transport.drain_commands()):
                time.sleep(0.01)
            drained[0].started = True
            time.sleep(0.5)
            drained[0].resolve({"status": "ok", "code": 200, "result": {"output": "done"}})

        worker = threading.Thread(target=run_slowly)
        worker.start()
        status, body = _http(transport, "POST", "/command", json.dumps({"op": "script.run"}))
        worker.join()
    assert status == "HTTP/1.1 200 OK"
    assert body is not None and body["result"] == {"output": "done"}


def test_every_response_carries_api_version() -> None:
    # Cached endpoint (/modes): the api_version stamp must be present at the top level.
    transport = WebSocketTransport(
        BridgeConfig(host="127.0.0.1", port=0), modes_schema={"modes": []}
    )
    transport.start()
    _wait_active(transport)
    try:
        status, body = _http(transport, "GET", "/modes")
    finally:
        transport.stop()
    assert status == "HTTP/1.1 200 OK"
    assert body is not None and body["api_version"] == API_VERSION


def test_get_capabilities_lists_version_endpoints_ops() -> None:
    transport = WebSocketTransport(
        BridgeConfig(host="127.0.0.1", port=0), ops=("mode.set", "brush.activate")
    )
    transport.start()
    _wait_active(transport)
    try:
        status, body = _http(transport, "GET", "/capabilities")
    finally:
        transport.stop()
    assert status == "HTTP/1.1 200 OK"
    assert body is not None
    assert body["api_version"] == API_VERSION
    assert body["op"] == "query.capabilities"
    result = body["result"]
    assert result["api_version"] == API_VERSION
    assert result["protocol_version"] == "0.1"
    # sorted ops + reflect the ones injected at assembly.
    assert result["ops"] == ["brush.activate", "mode.set"]
    # endpoints: the catalog contains at least /capabilities and /command.
    paths = {e["path"] for e in result["endpoints"]}
    assert "/capabilities" in paths and "/command" in paths


def test_deeply_nested_json_is_a_400() -> None:
    with _running() as transport:
        status, body = _http(transport, "POST", "/command", "[" * 100_000)
    assert status == "HTTP/1.1 400 Bad Request"
    assert body is not None and body["error"] == "invalid JSON"


def test_undecodable_file_name_still_gets_a_reply() -> None:
    """Blender returns non-UTF-8 file names with lone surrogates."""

    def fake_exec(op: str, params: dict) -> dict:
        return {"status": "ok", "code": 200, "op": op, "result": {"value": "caf\udce9.png"}}

    with _running(drain_with=fake_exec) as transport:
        status, body = _http(transport, "POST", "/command", json.dumps({"op": "property.get"}))
    assert status == "HTTP/1.1 200 OK"
    assert body is not None and body["result"] == {"value": "caf?.png"}


# --- GET /brushes/preview --------------------------------------------------------

_PREVIEW = "/brushes/preview?asset_library_type=ESSENTIALS&relative_asset_identifier="


def _get_raw(transport: WebSocketTransport, path: str) -> tuple[int, str | None, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", transport.port, timeout=3)
    try:
        connection.request("GET", path)
        reply = connection.getresponse()
        return reply.status, reply.getheader("Content-Type"), reply.read()
    finally:
        connection.close()


def test_brush_preview_is_served_as_png() -> None:
    png = b"\x89PNG\r\n\x1a\n\x00\xff"
    seen = []

    def fake_exec(op: str, params: dict) -> dict:
        seen.append((op, params))
        url = "data:image/png;base64," + base64.b64encode(png).decode()
        return {"status": "ok", "code": 200, "result": {"preview": url, "size": 144}}

    with _running(drain_with=fake_exec) as transport:
        for name in ("Clay%20Strips", "Clay+Strips"):
            reply = _get_raw(transport, f"{_PREVIEW}brushes%2Fe.blend/Brush/{name}")
            assert reply == (200, "image/png", png)
    params = {
        "asset_library_type": "ESSENTIALS",
        "relative_asset_identifier": "brushes/e.blend/Brush/Clay Strips",
    }
    assert seen == [("query.brush_preview", params)] * 2


@pytest.mark.parametrize("code", [400, 404])
def test_brush_preview_errors_keep_the_envelope(code: int) -> None:
    def fake_exec(op: str, params: dict) -> dict:
        return {"status": "error", "code": code, "error": "no"}

    with _running(drain_with=fake_exec) as transport:
        status, content_type, body = _get_raw(transport, _PREVIEW + "x")
    assert (status, content_type) == (code, "application/json")
    assert json.loads(body) == {
        "status": "error", "code": code, "error": "no",
        "op": "query.brush_preview", "api_version": API_VERSION,
    }


def test_cached_brush_preview_is_fast(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real op and cache behind the real server; only the .blend read is fake.

    Goal: 50 ms once cached. Whether the cache is used is counted, not timed. The time is the
    best of many requests: a busy machine slows some of them down, a regression all of them.
    """
    blend = tmp_path / "assets" / "brushes" / "e.blend"
    blend.parent.mkdir(parents=True)
    blend.touch()
    png = bytes(range(256)) * 80  # 20 kB, as a real preview

    reads = []

    def load(_path: str, name: str) -> tuple[bool, bytes]:
        reads.append(name)
        return True, png

    monkeypatch.setattr(brush_reader, "_load_key_preview", load)
    monkeypatch.setattr(brush_reader, "_key_preview_cache", {})
    monkeypatch.setattr(brush_reader, "_asset_roots", lambda: (str(tmp_path / "assets"), {}))
    monkeypatch.setitem(sys.modules, "bpy", types.ModuleType("bpy"))
    with _running(drain_with=CommandExecutor().execute) as transport:
        durations = []
        for _ in range(31):
            started = time.perf_counter()
            reply = _get_raw(transport, _PREVIEW + "brushes/e.blend/Brush/X")
            assert reply == (200, "image/png", png)
            durations.append(time.perf_counter() - started)
    assert reads == ["X"], "the .blend is read once, for the first request"
    assert min(durations[1:]) < 0.05
