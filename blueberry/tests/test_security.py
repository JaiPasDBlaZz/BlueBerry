# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Access guard of the bridge: a web page must not be able to drive Blender.

Regression: `POST /command` accepted any origin, as `text/plain`, and
returned `Access-Control-Allow-Origin: *` — a site open in the browser
could run commands and read the result. The Stream Deck plugin (native
program, without an Origin header) must keep working without any configuration.
"""

from __future__ import annotations

import time

from blueberry.core.config import BridgeConfig
from blueberry.tests import test_server_command as http
from blueberry.tests._ws_client import running
from blueberry.transport.security import (
    AccessPolicy,
    check_request,
    is_json_content_type,
)

_POLICY = AccessPolicy.for_server("localhost", ("http://localhost:5173",))
_EVIL = "https://site-malveillant.example"


# --- pure logic --------------------------------------------------------------


def test_no_web_origin_is_allowed_by_default() -> None:
    policy = AccessPolicy.for_server("localhost", BridgeConfig().allowed_origins)
    for origin in ("http://localhost:5173", "http://127.0.0.1:5173", "http://localhost"):
        assert check_request({"origin": origin}, policy) is not None
        assert policy.cors_origin(origin) is None
    assert check_request({"host": "localhost:17112"}, policy) is None  # local programs


def test_requests_without_origin_are_accepted() -> None:
    """Stream Deck plugin, curl: no Origin header."""
    assert check_request({"host": "localhost:17112"}, _POLICY) is None
    assert check_request({"host": "127.0.0.1:17112"}, _POLICY) is None
    assert check_request({"host": "[::1]:17112"}, _POLICY) is None
    assert check_request({}, _POLICY) is None


def test_foreign_origins_are_refused() -> None:
    assert check_request({"origin": _EVIL}, _POLICY) is not None
    assert check_request({"origin": "null"}, _POLICY) is not None  # iframe sandbox, file://
    assert check_request({"origin": "http://localhost:5174"}, _POLICY) is not None


def test_whitelisted_origin_is_accepted_case_and_slash_insensitive() -> None:
    assert check_request({"origin": "http://LOCALHOST:5173/"}, _POLICY) is None
    assert _POLICY.cors_origin("http://localhost:5173") == "http://localhost:5173"
    assert _POLICY.cors_origin(_EVIL) is None
    assert _POLICY.cors_origin(None) is None


def test_dns_rebinding_host_is_refused() -> None:
    """A rigged domain resolving to 127.0.0.1 keeps its name in Host."""
    assert check_request({"host": "attacker.example:17112"}, _POLICY) is not None


def test_any_interface_binding_skips_host_check_but_not_origin() -> None:
    lan = AccessPolicy.for_server("0.0.0.0", ())
    assert check_request({"host": "192.168.1.20:17112"}, lan) is None
    assert check_request({"host": "192.168.1.20:17112", "origin": _EVIL}, lan) is not None


def test_json_content_type() -> None:
    assert is_json_content_type({"content-type": "application/json"})
    assert is_json_content_type({"content-type": "Application/JSON; charset=utf-8"})
    assert not is_json_content_type({"content-type": "text/plain"})
    assert not is_json_content_type({})


# --- real attacks against the server -----------------------------------------

_CMD = '{"op":"property.get","params":{"path":"scene.name"}}'


def _ok(op: str, params: dict) -> dict:
    return {"status": "ok", "code": 200, "op": op, "result": {"value": "Scene"}}


def test_cross_site_command_is_refused_without_cors() -> None:
    with http._running(drain_with=_ok) as transport:
        status, headers, body = http._http_full(
            transport, "POST", "/command", _CMD, {"Origin": _EVIL}, content_type="text/plain"
        )
    assert status == "HTTP/1.1 403 Forbidden"
    assert "Access-Control-Allow-Origin" not in headers
    assert body is not None and body["code"] == 403


def test_text_plain_command_is_refused_even_without_origin() -> None:
    with http._running(drain_with=_ok) as transport:
        status, _, body = http._http_full(
            transport, "POST", "/command", _CMD, content_type="text/plain"
        )
    assert status == "HTTP/1.1 415 Unsupported Media Type"
    assert body is not None and body["code"] == 415


def test_stream_deck_plugin_request_still_works() -> None:
    """No Origin, local Host, JSON: exactly what the plugin sends."""
    with http._running(drain_with=_ok) as transport:
        status, headers, body = http._http_full(transport, "POST", "/command", _CMD)
    assert status == "HTTP/1.1 200 OK"
    assert body is not None and body["status"] == "ok"
    assert "Access-Control-Allow-Origin" not in headers


def test_whitelisted_web_client_gets_its_origin_back() -> None:
    with http._running(drain_with=_ok, allowed_origins=("http://localhost:5173",)) as transport:
        status, headers, _ = http._http_full(
            transport, "POST", "/command", _CMD, {"Origin": "http://localhost:5173"}
        )
    assert status == "HTTP/1.1 200 OK"
    assert "Access-Control-Allow-Origin: http://localhost:5173" in headers
    assert "Access-Control-Allow-Origin: *" not in headers


def test_dns_rebinding_request_is_refused() -> None:
    with http._running(drain_with=_ok) as transport:
        status, _, _ = http._http_full(
            transport, "GET", "/capabilities", extra_headers={"Host": "attacker.example:17112"}
        )
    assert status == "HTTP/1.1 403 Forbidden"


def test_cross_site_websocket_is_refused() -> None:
    """A WebSocket opened by a web page must not read the context."""
    import base64
    import os
    import socket

    with running() as transport:
        port = transport.port
        s = socket.create_connection(("127.0.0.1", port), timeout=3)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        s.sendall(
            (
                f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: {_EVIL}\r\n"
                "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        deadline = time.monotonic() + 2
        raw = b""
        while b"\r\n\r\n" not in raw and time.monotonic() < deadline:
            chunk = s.recv(4096)
            if not chunk:
                break
            raw += chunk
        s.close()
    assert raw.startswith(b"HTTP/1.1 403")


def test_simple_get_from_another_page_is_refused() -> None:
    """`<img src>` or a link: no Origin, but browsers say where the request comes from."""
    for site in ("cross-site", "same-site", "Cross-Site", " SAME-SITE "):
        assert check_request({"sec-fetch-site": site}, _POLICY) is not None
    for site in ("none", "same-origin"):  # address typed by the user
        assert check_request({"sec-fetch-site": site}, _POLICY) is None
    allowed = {"origin": "http://localhost:5173", "sec-fetch-site": "same-site"}
    assert check_request(allowed, _POLICY) is None


def test_ipv6_address_is_accepted_in_the_host_header() -> None:
    policy = AccessPolicy.for_server("fd00::12", ())
    assert check_request({"host": "[fd00::12]:17112"}, policy) is None
