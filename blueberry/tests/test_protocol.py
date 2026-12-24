# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Protocol message tests."""

from __future__ import annotations

import json

from blueberry.transport import protocol


def test_messages_are_compact_json() -> None:
    raw = protocol.message("changes", seq=3, values={"mode": "EDIT_MESH"})
    assert b" " not in raw
    assert json.loads(raw) == {"type": "changes", "seq": 3, "values": {"mode": "EDIT_MESH"}}
    welcome = json.loads(protocol.welcome())
    assert welcome["type"] == "welcome" and welcome["protocol_version"] == "0.1"


def test_parse_watch_paths() -> None:
    assert protocol.parse_watch_paths(["mode", " mode ", "scene.frame_current"]) == [
        "mode",
        "scene.frame_current",
    ]
    assert protocol.parse_watch_paths([]) == []
    assert protocol.parse_watch_paths("mode") is None
    assert protocol.parse_watch_paths([1]) is None
    assert protocol.parse_watch_paths(["x"] * (protocol.MAX_WATCH_PATHS + 1)) is None
