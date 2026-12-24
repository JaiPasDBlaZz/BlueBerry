# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests of the WebSocket protocol: watch, state, changes, command."""

from __future__ import annotations

import json
import threading
import time

from blueberry.tests._ws_client import connect, masked, messages, running
from blueberry.transport import ws_framing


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


def test_welcome_then_watch_state_and_changes() -> None:
    with running() as transport:
        s, buf = connect(transport.port), bytearray()
        got = _until(s, buf, lambda m: len(m) >= 1)
        assert got[0]["type"] == "welcome" and got[0]["protocol_version"] == "0.1"

        _send(s, {"type": "watch", "id": 1, "paths": ["mode", "scene.frame_current"]})
        got = _until(s, buf, lambda m: any(x["type"] == "result" for x in m))
        assert got[0] == {
            "type": "result", "id": 1, "op": "watch", "status": "ok", "code": 200,
            "result": {"paths": ["mode", "scene.frame_current"]},
        }
        _wait(lambda: transport.watched_paths == {"mode", "scene.frame_current"})
        assert transport.consume_refresh() is True

        transport.publish({"mode": "OBJECT", "scene.frame_current": 1})
        got = _until(s, buf, lambda m: any(x["type"] == "state" for x in m))
        state = next(x for x in got if x["type"] == "state")
        assert state["values"] == {"mode": "OBJECT", "scene.frame_current": 1}

        transport.publish({"mode": "OBJECT", "scene.frame_current": 2})
        got = _until(s, buf, lambda m: any(x["type"] == "changes" for x in m))
        assert got[-1]["values"] == {"scene.frame_current": 2}  # delta only
        assert got[-1]["seq"] == state["seq"] + 1
        s.close()


def test_address_parameters_are_ignored() -> None:
    """Clients older than 0.1 connect with `?protocol=2`."""
    with running() as transport:
        s = connect(transport.port, "/?protocol=2")
        got = _until(s, bytearray(), lambda m: len(m) >= 1)
        assert got[0]["type"] == "welcome" and got[0]["protocol_version"] == "0.1"
        s.close()


def test_invalid_watch_and_unknown_type_are_reported() -> None:
    with running() as transport:
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "watch", "id": "w", "paths": "mode"})
        _send(s, {"type": "dance", "id": 9})
        s.sendall(masked(ws_framing.OP_TEXT, b"{nope"))
        got = _until(s, buf, lambda m: len(m) >= 4)
        assert got[1]["type"] == "result" and got[1]["code"] == 400
        assert got[2]["type"] == "error" and got[2]["id"] == 9
        assert got[3]["type"] == "error"
        s.close()


def test_command_result_is_sent_before_the_changes_it_caused() -> None:
    with running() as transport:
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "watch", "id": 1, "paths": ["mode"]})
        _wait(lambda: transport.watched_paths == {"mode"})
        transport.publish({"mode": "OBJECT"})
        _until(s, buf, lambda m: any(x["type"] == "state" for x in m))

        _send(s, {"type": "command", "id": "c1", "op": "mode.set", "params": {"mode": "SCULPT"}})
        pending: list = []
        _wait(lambda: pending.extend(transport.drain_commands()) or bool(pending))
        assert (pending[0].op, pending[0].params) == ("mode.set", {"mode": "SCULPT"})
        # The engine resolves then publishes the new state right away (same tick).
        pending[0].resolve({"status": "ok", "code": 200, "result": {"mode": "SCULPT"}})
        transport.publish({"mode": "SCULPT"})

        got = _until(s, buf, lambda m: any(x["type"] == "changes" for x in m))
        kinds = [x["type"] for x in got]
        assert kinds.index("result") < kinds.index("changes")
        result = got[kinds.index("result")]
        assert result["id"] == "c1" and result["op"] == "mode.set" and result["code"] == 200
        s.close()


def test_malformed_command_rejected_without_queueing() -> None:
    with running() as transport:
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "command", "id": 2, "op": "", "params": {}})
        got = _until(s, buf, lambda m: len(m) >= 2)
        assert got[1]["type"] == "result" and got[1]["code"] == 400
        assert transport.drain_commands() == []
        s.close()


def test_watched_paths_union_and_cleanup_on_disconnect() -> None:
    with running() as transport:
        a, b = connect(transport.port), connect(transport.port)
        _send(a, {"type": "watch", "id": 1, "paths": ["mode"]})
        _send(b, {"type": "watch", "id": 1, "paths": ["mode", "area.ui_type"]})
        _wait(lambda: transport.watched_paths == {"mode", "area.ui_type"})
        b.close()
        _wait(lambda: transport.watched_paths == {"mode"})
        a.close()
        _wait(lambda: transport.client_count == 0)


def test_oversized_frame_closes_with_1009() -> None:
    with running() as transport:
        s, buf = connect(transport.port), bytearray()
        # 64-bit header announcing 2 MiB (> MAX_MESSAGE_SIZE), zero mask.
        header = bytes([0x81, 0x80 | 127]) + (2 << 20).to_bytes(8, "big") + b"\0\0\0\0"
        s.sendall(header)
        from blueberry.tests._ws_client import frames

        closes = [
            f for f in frames(s, buf, time.monotonic() + 1.0) if f.opcode == ws_framing.OP_CLOSE
        ]
        assert closes and int.from_bytes(closes[0].payload[:2], "big") == 1009
        s.close()


def test_publish_from_another_thread_is_safe() -> None:
    with running() as transport:
        s, buf = connect(transport.port), bytearray()
        _send(s, {"type": "watch", "id": 1, "paths": ["n"]})
        _wait(lambda: transport.watched_paths == {"n"})

        def spam() -> None:
            for i in range(200):
                transport.publish({"n": i})

        threads = [threading.Thread(target=spam) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        got = _until(
            s, buf,
            lambda m: any(x.get("values", {}).get("n") == 199 for x in m[-1:]),
        )
        assert got[-1]["values"]["n"] == 199
        s.close()
