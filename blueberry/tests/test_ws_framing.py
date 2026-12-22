# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""WebSocket handshake and framing tests (RFC 6455)."""

from __future__ import annotations

import pytest

from blueberry.transport import ws_framing


def test_accept_key_rfc6455_vector() -> None:
    # Vector from RFC 6455 §1.3.
    assert (
        ws_framing.compute_accept_key("dGhlIHNhbXBsZSBub25jZQ==")
        == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
    )


def test_parse_http_websocket_upgrade() -> None:
    raw = (
        b"GET /ws HTTP/1.1\r\n"
        b"Host: localhost:17112\r\n"
        b"Upgrade: websocket\r\n"
        b"Connection: Upgrade\r\n"
        b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        b"\r\n"
    )
    req = ws_framing.parse_http_request(raw)
    assert req is not None
    assert req.method == "GET"
    assert req.is_websocket_upgrade() is True


def test_parse_http_plain_get_context() -> None:
    raw = b"GET /paths HTTP/1.1\r\nHost: localhost\r\n\r\n"
    req = ws_framing.parse_http_request(raw)
    assert req is not None
    assert req.path == "/paths"
    assert req.is_websocket_upgrade() is False


def test_parse_http_refuses_two_different_hosts_or_origins() -> None:
    """The access guard must read the same value as anything else that reads the request."""
    for first, second in (
        ("Host: evil.example", "Host: localhost"),
        ("host: localhost", "HOST: evil.example"),
        ("Origin: https://evil.example", "Origin: http://localhost:5173"),
    ):
        raw = f"GET / HTTP/1.1\r\n{first}\r\n{second}\r\n\r\n".encode()
        assert ws_framing.parse_http_request(raw) is None, (first, second)
    same = b"GET / HTTP/1.1\r\nHost: localhost\r\nHost: localhost\r\nAccept: a\r\nAccept: b\r\n\r\n"
    req = ws_framing.parse_http_request(same)
    assert req is not None and req.headers["host"] == "localhost" and req.headers["accept"] == "b"


def test_text_frame_roundtrip() -> None:
    encoded = ws_framing.encode_text_frame("hello")
    decoded = ws_framing.decode_frame(encoded)
    assert decoded is not None
    frame, consumed = decoded
    assert frame.opcode == ws_framing.OP_TEXT
    assert frame.payload == b"hello"
    assert consumed == len(encoded)


def test_decode_masked_client_frame() -> None:
    # Client frame: FIN+TEXT, MASK=1, len=5, mask + masked "Hello" (RFC 6455 §5.7).
    masked = bytes([0x81, 0x85, 0x37, 0xFA, 0x21, 0x3D, 0x7F, 0x9F, 0x4D, 0x51, 0x58])
    decoded = ws_framing.decode_frame(masked)
    assert decoded is not None
    frame, _ = decoded
    assert frame.payload == b"Hello"


def test_decode_incomplete_returns_none() -> None:
    assert ws_framing.decode_frame(b"\x81") is None
    # Header announces 5 bytes but payload truncated.
    assert ws_framing.decode_frame(b"\x81\x05ab") is None


def test_close_frame_carries_code() -> None:
    decoded = ws_framing.decode_frame(ws_framing.encode_close_frame(1001))
    assert decoded is not None
    frame, _ = decoded
    assert frame.opcode == ws_framing.OP_CLOSE
    assert frame.payload == (1001).to_bytes(2, "big")


def test_unmask_matches_naive_xor() -> None:
    import os

    for size in (0, 1, 3, 4, 5, 125, 1000):
        payload, key = os.urandom(size), os.urandom(4)
        naive = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
        assert ws_framing.unmask(payload, key) == naive


def _client_frame(opcode: int, payload: bytes, fin: bool = True) -> bytes:
    key = b"\x01\x02\x03\x04"
    head = bytes([(0x80 if fin else 0) | opcode])
    n = len(payload)
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 1 << 16:
        head += bytes([0x80 | 126]) + n.to_bytes(2, "big")
    else:
        head += bytes([0x80 | 127]) + n.to_bytes(8, "big")
    return head + key + ws_framing.unmask(payload, key)


def test_decode_frame_rejects_oversized_announcement() -> None:
    header = bytes([0x81, 0x80 | 127]) + (2 << 20).to_bytes(8, "big")
    with pytest.raises(ws_framing.FrameError) as exc:
        ws_framing.decode_frame(header, max_size=1 << 20)
    assert exc.value.code == ws_framing.CLOSE_TOO_BIG


def test_message_reader_reassembles_fragments_around_control_frames() -> None:
    reader = ws_framing.MessageReader()
    stream = (
        _client_frame(ws_framing.OP_TEXT, b"hel", fin=False)
        + _client_frame(ws_framing.OP_PING, b"p")
        + _client_frame(ws_framing.OP_CONTINUATION, b"lo")
    )
    for i in range(0, len(stream), 3):  # arrives in small chunks
        reader.feed(stream[i : i + 3])
    first = reader.next()
    assert first is not None and first.opcode == ws_framing.OP_PING
    message = reader.next()
    assert message is not None
    assert (message.opcode, message.payload) == (ws_framing.OP_TEXT, b"hello")
    assert reader.next() is None


def test_message_reader_bounds_reassembled_size() -> None:
    reader = ws_framing.MessageReader(max_size=100)
    reader.feed(_client_frame(ws_framing.OP_TEXT, b"x" * 60, fin=False))
    assert reader.next() is None
    reader.feed(_client_frame(ws_framing.OP_CONTINUATION, b"x" * 60))
    with pytest.raises(ws_framing.FrameError) as exc:
        reader.next()
    assert exc.value.code == ws_framing.CLOSE_TOO_BIG


def test_message_reader_rejects_orphan_continuation() -> None:
    reader = ws_framing.MessageReader()
    reader.feed(_client_frame(ws_framing.OP_CONTINUATION, b"x"))
    with pytest.raises(ws_framing.FrameError):
        reader.next()


def test_http_request_query_and_keep_alive() -> None:
    req = ws_framing.parse_http_request(
        b"GET /paths/?paths=mode,scene.name&x HTTP/1.1\r\nHost: a\r\n\r\n"
    )
    assert req is not None
    assert req.path == "/paths"
    assert req.query["paths"] == "mode,scene.name"
    assert req.keep_alive
    closing = ws_framing.parse_http_request(
        b"GET / HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n"
    )
    assert closing is not None and not closing.keep_alive
    old = ws_framing.parse_http_request(b"GET / HTTP/1.0\r\nHost: a\r\n\r\n")
    assert old is not None and not old.keep_alive


def test_reader_limits_fragments_and_control_frames() -> None:
    def frame(first: int, payload: bytes = b"") -> bytes:
        size = bytes([126]) + len(payload).to_bytes(2, "big")
        return bytes([first]) + (size if len(payload) > 125 else bytes([len(payload)])) + payload

    reader = ws_framing.MessageReader()
    reader.feed(frame(ws_framing.OP_TEXT) + frame(0) * 5000)  # empty: no size to add up
    with pytest.raises(ws_framing.FrameError) as too_many:
        reader.next()
    assert too_many.value.code == ws_framing.CLOSE_TOO_BIG

    reader = ws_framing.MessageReader()
    reader.feed(frame(0x80 | ws_framing.OP_PING, b"x" * 126))
    with pytest.raises(ws_framing.FrameError) as too_long:
        reader.next()
    assert too_long.value.code == ws_framing.CLOSE_PROTOCOL_ERROR
