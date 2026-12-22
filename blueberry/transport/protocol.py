# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""JSON messages of the WebSocket protocol. PURE. NEVER imports bpy.

Bidirectional: the client observes bpy paths (`watch`) and sends commands (`command`);
the server replies (`result`) and only pushes the values that change (`state` then
`changes`).
"""

from __future__ import annotations

import json
from typing import Any

from ..core.paths import MAX_WATCH_PATHS, parse_watch_paths  # noqa: F401 - re-export

PROTOCOL_VERSION = "0.1"  # WebSocket messages
API_VERSION = "0.1"  # HTTP surface (endpoints + envelope)
SERVER_NAME = "blueberry"

_dumps = json.JSONEncoder(separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode


def dumps(obj: Any) -> bytes:
    """Compact UTF-8 JSON (a single serialization per message). PURE.

    Blender returns file names that are not UTF-8 with lone surrogates, which UTF-8 cannot
    encode: they become `?` instead of losing the whole message.
    """
    return _dumps(obj).encode("utf-8", "replace")


def message(msg_type: str, **fields: Any) -> bytes:
    """`{"type": ..., **fields}` as compact JSON. PURE."""
    return dumps({"type": msg_type, **fields})


def welcome() -> bytes:
    return message(
        "welcome", protocol_version=PROTOCOL_VERSION, api_version=API_VERSION, server=SERVER_NAME
    )
