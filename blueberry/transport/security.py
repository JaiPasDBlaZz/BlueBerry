# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Access guard of the local server (HTTP + WebSocket). PURE. NEVER imports bpy.

THREAT: the bridge listens on localhost and runs Blender commands. Without a guard,
any WEB PAGE opened by the user could drive Blender: a
`fetch("http://localhost:17112/command", {method: "POST", body: …})` as `text/plain`
goes through without a CORS preflight, and `Access-Control-Allow-Origin: *` even let it read
the response. Same for a cross-site WebSocket (reading the context).

COUNTERMEASURE (no configuration on the user side):
- A browser sends the `Origin` header on a cross-site POST, `fetch` or WebSocket. The
  Stream Deck plugin (native program) and command-line tools send none. => any request
  carrying an `Origin` outside the allowlist is refused (403).
- A simple GET (`<img src>`, link) has no `Origin`: the page cannot read the reply, but it
  would make Blender work. Browsers mark it with `Sec-Fetch-Site`: refused too.
- The `Host` header must designate the local machine: blocks *DNS rebinding* (a
  rigged domain resolving to 127.0.0.1 keeps its own name in `Host`).
- `POST /command` requires `Content-Type: application/json` (defense in depth: an
  HTML form or a “simple” fetch cannot send it without a preflight).
- CORS headers are never `*` anymore: only an origin from the allowlist
  (addon preferences, e.g. the test web client) is sent back.

Malicious local processes are out of scope: they have access to the
machine anyway.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

# Names designating the local machine in the Host header.
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]", "::1"})
# “All interfaces” addresses: the user chose to expose the bridge to the local
# network (e.g. Stream Deck on another PC), so checking the Host makes no sense anymore.
_ANY_INTERFACE = frozenset({"", "0.0.0.0", "::", "[::]"})


@dataclass(frozen=True, slots=True)
class AccessPolicy:
    """Who is allowed to talk to the bridge."""

    allowed_origins: frozenset[str]
    allowed_hosts: frozenset[str] | None  # None = no Host check

    @classmethod
    def for_server(cls, bind_host: str, allowed_origins: Iterable[str]) -> AccessPolicy:
        """Policy of a server bound to `bind_host`, with the origin allowlist."""
        origins = frozenset(_normalize_origin(o) for o in allowed_origins if o.strip())
        host = bind_host.strip().lower()
        if host in _ANY_INTERFACE:
            return cls(origins, None)
        # IPv6: the Host header puts the address in brackets, the preference may not.
        bracketed = f"[{host}]" if ":" in host and not host.startswith("[") else host
        return cls(origins, _LOOPBACK_HOSTS | {host, bracketed})

    def cors_origin(self, origin: str | None) -> str | None:
        """Origin to send back in `Access-Control-Allow-Origin` (None = no header)."""
        if origin is None:
            return None
        normalized = _normalize_origin(origin)
        return origin if normalized in self.allowed_origins else None


def check_request(headers: Mapping[str, str], policy: AccessPolicy) -> str | None:
    """Reason a request is refused (lowercase headers), or None if accepted. PURE."""
    origin = headers.get("origin")
    if origin is not None and _normalize_origin(origin) not in policy.allowed_origins:
        # Also covers `Origin: null` (sandboxed iframe, file://…).
        return f"origin not allowed: {origin}"
    fetch_site = headers.get("sec-fetch-site", "").strip().lower()
    if origin is None and fetch_site in ("cross-site", "same-site"):
        return "request from another web page"
    host = headers.get("host")
    if policy.allowed_hosts is not None and host is not None:
        if _hostname(host) not in policy.allowed_hosts:
            return f"host not allowed: {host}"
    return None


def is_json_content_type(headers: Mapping[str, str]) -> bool:
    """True if the body is declared as JSON (`application/json`, parameters tolerated)."""
    media_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return media_type == "application/json"


def _normalize_origin(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


def _hostname(host_header: str) -> str:
    """`localhost:17112` -> `localhost` ; `[::1]:17112` -> `[::1]`."""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host
