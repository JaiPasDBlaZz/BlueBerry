# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTP REST endpoints: single route table. THREAD: server (asyncio).

NEVER touches bpy: a “live” route is an op run on the main thread
via the command queue (`dispatch_op`), a “static” route is served here.
The same table feeds the routing AND `GET /capabilities`: they cannot
get out of sync.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, unquote_plus

from ..core.editors import editors_schema
from ..transport import security
from ..transport.protocol import API_VERSION, PROTOCOL_VERSION, SERVER_NAME
from ..transport.ws_framing import HttpRequest

Payload = dict[str, Any]
# (op, params) -> (HTTP code, envelope {status, code, op, result|error})
DispatchOp = Callable[[str, dict[str, Any]], Awaitable[Payload]]

STATUS_LINES = {
    200: "200 OK",
    204: "204 No Content",
    400: "400 Bad Request",
    403: "403 Forbidden",
    404: "404 Not Found",
    409: "409 Conflict",
    413: "413 Payload Too Large",
    415: "415 Unsupported Media Type",
    500: "500 Internal Server Error",
    503: "503 Service Unavailable",
}


def status_line(code: int) -> str:
    return STATUS_LINES.get(code, "500 Internal Server Error")


def ok(op: str, result: Any) -> Payload:
    """Uniform envelope of a successful response (identical to live ops)."""
    return {"status": "ok", "code": 200, "op": op, "result": result}


def error(code: int, message: str, op: str | None = None) -> Payload:
    payload: Payload = {"status": "error", "code": code, "error": message}
    if op is not None:
        payload["op"] = op
    return payload


# --- Query string parameters -> op params -------------------------------------


def _pick(*names: str) -> Callable[[dict[str, str]], dict[str, Any]]:
    """Copy the non-empty query parameters `names` as is (decoded)."""

    def build(query: dict[str, str]) -> dict[str, Any]:
        return {n: unquote(query[n]) for n in names if query.get(n)}

    return build


def _keymap_params(query: dict[str, str]) -> dict[str, Any]:
    params = _pick("mode", "editor")(query)
    if "include_generic" in query:
        params["include_generic"] = query["include_generic"].lower() not in ("0", "false")
    return params


def _brush_preview_params(query: dict[str, str]) -> dict[str, Any]:
    """Brush names contain spaces, which URLSearchParams and others send as `+`."""
    names = ("asset_library_type", "asset_library_identifier", "relative_asset_identifier")
    return {n: unquote_plus(query[n]) for n in names if query.get(n)}


def _paths_params(query: dict[str, str]) -> dict[str, Any]:
    raw = unquote(query.get("paths", ""))
    return {"paths": [p for p in (s.strip() for s in raw.split(",")) if p]}


@dataclass(frozen=True, slots=True)
class Binary:
    """Successful response that is not JSON (errors always keep the envelope)."""

    content_type: str
    data: bytes


def _preview_png(payload: Payload) -> Binary:
    """Image of a `query.brush_preview` result (data URL, as ops only return JSON)."""
    return Binary("image/png", base64.b64decode(payload["result"]["preview"].split(",", 1)[1]))


@dataclass(frozen=True, slots=True)
class Route:
    method: str
    path: str
    op: str
    kind: str  # "live" (main thread) | "static" (served here)
    params: Callable[[dict[str, str]], dict[str, Any]] = lambda _q: {}
    binary: Callable[[Payload], Binary] | None = None  # None: the envelope is served as is


ROUTES: tuple[Route, ...] = (
    Route("GET", "/paths", "query.paths", "live", _paths_params),
    Route("GET", "/brushes", "query.brushes", "live"),
    Route(
        "GET", "/brushes/preview", "query.brush_preview", "live",
        _brush_preview_params, _preview_png,
    ),
    Route("GET", "/brush-previews", "query.brush_previews", "live", _pick("mode")),
    Route("GET", "/objects", "query.objects", "live"),
    Route("GET", "/modes", "query.modes", "static"),
    Route("GET", "/menus", "query.menus", "live", _pick("prefix")),
    Route("GET", "/ops", "query.ops", "live", _pick("category", "index")),
    Route("GET", "/radial-controls", "query.radial_controls", "live", _pick("mode")),
    Route("GET", "/keymap", "query.keymap", "live", _keymap_params),
    Route("GET", "/editors", "query.editors", "static"),
    Route("GET", "/capabilities", "query.capabilities", "static"),
)
_BY_KEY = {(r.method, r.path): r for r in ROUTES}


def endpoints_schema() -> list[dict[str, str]]:
    """Route catalog for `GET /capabilities` (derived from the table)."""
    routes = [{"method": r.method, "path": r.path, "kind": r.kind, "op": r.op} for r in ROUTES]
    return [*routes, {"method": "POST", "path": "/command", "kind": "live"}]


class HttpRouter:
    """Serve an HTTP request -> (code, JSON payload or Binary). No mutable state."""

    def __init__(
        self,
        *,
        dispatch_op: DispatchOp,
        modes_schema: dict[str, Any] | None = None,
        ops: tuple[str, ...] = (),
    ) -> None:
        self._dispatch_op = dispatch_op
        self._static: dict[str, Callable[[], Any]] = {
            "query.modes": lambda: modes_schema or {},
            "query.editors": lambda: {"editors": editors_schema()},
            "query.capabilities": lambda: {
                "api_version": API_VERSION,
                "protocol_version": PROTOCOL_VERSION,
                "server": SERVER_NAME,
                "endpoints": endpoints_schema(),
                "ops": sorted(ops),
            },
        }

    async def handle(self, request: HttpRequest, body: bytes) -> tuple[int, Payload | Binary]:
        """Route the request. Does not raise (errors -> error envelope)."""
        if request.method == "POST" and request.path == "/command":
            return await self._command(request, body)
        route = _BY_KEY.get((request.method, request.path))
        if route is None:
            return 404, error(404, f"unknown route: {request.method} {request.path}")
        if route.kind == "static":
            return 200, ok(route.op, self._static[route.op]())
        payload = await self._dispatch_op(route.op, route.params(request.query))
        if route.binary is not None and payload.get("status") == "ok":
            return 200, route.binary(payload)
        return int(payload.get("code", 200)), payload

    async def _command(self, request: HttpRequest, body: bytes) -> tuple[int, Payload]:
        if not security.is_json_content_type(request.headers):
            # Defense in depth: an HTML form / “simple” fetch cannot
            # set this type without a CORS preflight.
            return 415, error(415, "Content-Type: application/json required")
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):  # RecursionError: nested too deeply
            return 400, error(400, "invalid JSON")
        if not isinstance(parsed, dict):
            return 400, error(400, "JSON object expected")
        op, params = parsed.get("op"), parsed.get("params", {})
        if not isinstance(op, str) or not op:
            return 400, error(400, "'op' field required")
        if not isinstance(params, dict):
            return 400, error(400, "'params' must be an object")
        payload = await self._dispatch_op(op, params)
        return int(payload.get("code", 200)), payload
