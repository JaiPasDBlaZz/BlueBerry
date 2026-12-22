# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTP/1.1 and WebSocket framing (RFC 6455). PURE, testable outside Blender.

Bytes <-> structures, no asyncio or bpy: parsing HTTP requests, responses,
WS handshake, frame encoding/decoding (mask, fragmentation, bounded sizes).
"""

from __future__ import annotations

import base64
import hashlib
import struct
from dataclasses import dataclass

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# Opcodes RFC 6455
OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA

# RFC 6455 close codes §7.4.1
CLOSE_NORMAL = 1000
CLOSE_GOING_AWAY = 1001
CLOSE_PROTOCOL_ERROR = 1002
CLOSE_TOO_BIG = 1009

# Max size of a client message (frame or reassembled fragmented message). Clients
# only send JSON commands of a few hundred bytes: 1 MiB is plenty.
MAX_MESSAGE_SIZE = 1 << 20
# Fragments of one message: empty ones add nothing to its size, so they are counted.
_MAX_FRAGMENTS = 4096
_MAX_CONTROL_PAYLOAD = 125  # RFC 6455 §5.5


class FrameError(Exception):
    """Unreadable or out-of-bounds frame. `code` = WS close code to send back."""

    def __init__(self, code: int, reason: str) -> None:
        super().__init__(reason)
        self.code = code


# --- HTTP -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """HTTP request (request line + headers normalized to lowercase)."""

    method: str
    path: str  # without the query string
    query: dict[str, str]
    headers: dict[str, str]
    version: str = "HTTP/1.1"

    def is_websocket_upgrade(self) -> bool:
        """True if the request asks for a WebSocket upgrade."""
        return (
            "websocket" in self.headers.get("upgrade", "").lower()
            and "sec-websocket-key" in self.headers
        )

    @property
    def keep_alive(self) -> bool:
        """Persistent connection? (HTTP/1.1: yes unless `Connection: close`)."""
        connection = self.headers.get("connection", "").lower()
        if self.version == "HTTP/1.0":
            return "keep-alive" in connection
        return "close" not in connection


def parse_query(raw: str) -> dict[str, str]:
    """`a=1&b=2` -> {"a": "1", "b": "2"} (values not decoded, see protocol). PURE."""
    out: dict[str, str] = {}
    for pair in raw.split("&"):
        key, sep, value = pair.partition("=")
        if sep and key.strip():
            out[key.strip()] = value.strip()
    return out


_SINGLE_HEADERS = frozenset({"host", "origin"})


def parse_http_request(data: bytes) -> HttpRequest | None:
    """Parse the header of an HTTP request (up to CRLFCRLF). None if malformed. PURE."""
    try:
        text = data.decode("iso-8859-1")
    except ValueError:
        return None
    lines = text.split("\r\n\r\n", 1)[0].split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        return None
    target, _, query = parts[1].partition("?")
    headers: dict[str, str] = {}
    for line in lines[1:]:
        key, sep, value = line.partition(":")
        if not sep:
            continue
        name, value = key.strip().lower(), value.strip()
        # The access guard reads these two: with two different values, which one counts would
        # depend on who reads them. No real client sends them twice.
        if name in _SINGLE_HEADERS and headers.get(name, value) != value:
            return None
        headers[name] = value
    path = target.rstrip("/") or "/"
    version = parts[2] if len(parts) > 2 else "HTTP/1.0"
    return HttpRequest(parts[0], path, parse_query(query) if query else {}, headers, version)


_CORS_METHODS = "GET, POST, OPTIONS"


def cors_headers(origin: str | None) -> str:
    """CORS headers for ONE allowed origin (never `*`), or "" if none. PURE."""
    if not origin:
        return ""
    return (
        f"Access-Control-Allow-Origin: {origin}\r\n"
        "Vary: Origin\r\n"
        f"Access-Control-Allow-Methods: {_CORS_METHODS}\r\n"
        "Access-Control-Allow-Headers: Content-Type\r\n"
    )


def build_http_response(
    status: str,
    body: bytes = b"",
    *,
    content_type: str | None = "application/json",
    cors_origin: str | None = None,
    keep_alive: bool = False,
    extra_headers: str = "",
) -> bytes:
    """Full HTTP/1.1 response. `status` without the version, e.g. "200 OK". PURE."""
    head = f"HTTP/1.1 {status}\r\n"
    if body and content_type:
        head += f"Content-Type: {content_type}\r\n"
    head += (
        f"{cors_headers(cors_origin)}{extra_headers}"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: {'keep-alive' if keep_alive else 'close'}\r\n\r\n"
    )
    return head.encode("ascii") + body


# --- Handshake WS -------------------------------------------------------------


def compute_accept_key(sec_websocket_key: str) -> str:
    """Sec-WebSocket-Accept = base64(sha1(key + GUID)). PURE."""
    digest = hashlib.sha1((sec_websocket_key + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def build_handshake_response(accept_key: str) -> bytes:
    """101 Switching Protocols response. PURE."""
    return (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept_key}\r\n"
        "\r\n"
    ).encode("ascii")


# --- Frames -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Frame:
    """A decoded WebSocket frame."""

    opcode: int
    payload: bytes
    fin: bool = True


def _encode_frame(opcode: int, payload: bytes) -> bytes:
    """Server frame (FIN=1, unmasked). PURE."""
    length = len(payload)
    if length < 126:
        header = struct.pack("!BB", 0x80 | opcode, length)
    elif length < 65536:
        header = struct.pack("!BBH", 0x80 | opcode, 126, length)
    else:
        header = struct.pack("!BBQ", 0x80 | opcode, 127, length)
    return header + payload


def encode_text_frame(text: str | bytes) -> bytes:
    """Text frame (opcode 0x1), from a str or already encoded UTF-8. PURE."""
    return _encode_frame(OP_TEXT, text.encode("utf-8") if isinstance(text, str) else text)


def encode_ping_frame(payload: bytes = b"") -> bytes:
    """Frame ping (opcode 0x9). PURE."""
    return _encode_frame(OP_PING, payload)


def encode_pong_frame(payload: bytes = b"") -> bytes:
    """Frame pong (opcode 0xA). PURE."""
    return _encode_frame(OP_PONG, payload)


def encode_close_frame(code: int = CLOSE_NORMAL) -> bytes:
    """Close frame (opcode 0x8) with a status code. PURE."""
    return _encode_frame(OP_CLOSE, struct.pack("!H", code))


def unmask(payload: bytes, mask_key: bytes) -> bytes:
    """Unmask in a single integer XOR (≈100× faster than one byte at a time). PURE."""
    n = len(payload)
    if not n:
        return payload
    key = (mask_key * (n // 4 + 1))[:n]
    return (int.from_bytes(payload, "little") ^ int.from_bytes(key, "little")).to_bytes(
        n, "little"
    )


def decode_frame(
    buffer: bytes | bytearray, max_size: int = MAX_MESSAGE_SIZE
) -> tuple[Frame, int] | None:
    """Decode a frame at the start of `buffer` -> (Frame, bytes consumed), or None.

    None = incomplete buffer. Raises FrameError (1009) if the frame announces more than
    `max_size` bytes: we refuse BEFORE accumulating, memory stays bounded. PURE.
    """
    if len(buffer) < 2:
        return None
    b0, b1 = buffer[0], buffer[1]
    length = b1 & 0x7F
    offset = 2
    if length == 126:
        if len(buffer) < 4:
            return None
        length = struct.unpack_from("!H", buffer, 2)[0]
        offset = 4
    elif length == 127:
        if len(buffer) < 10:
            return None
        length = struct.unpack_from("!Q", buffer, 2)[0]
        offset = 10
    if length > max_size:
        raise FrameError(CLOSE_TOO_BIG, f"frame of {length} bytes (max {max_size})")
    masked = bool(b1 & 0x80)
    end = offset + (4 if masked else 0) + length
    if len(buffer) < end:
        return None
    payload = bytes(buffer[end - length : end])
    if masked:
        payload = unmask(payload, bytes(buffer[offset : offset + 4]))
    return Frame(opcode=b0 & 0x0F, payload=payload, fin=bool(b0 & 0x80)), end


class MessageReader:
    """Reassemble the messages of a client frame stream (fragmentation, control).

    `feed(chunk)` then `next()` until None. Control frames (ping/pong/close)
    are returned as is, even in the middle of a fragmented message. Memory bounded
    by `max_size` (raw buffer AND reassembled message). Raises FrameError.
    """

    def __init__(self, max_size: int = MAX_MESSAGE_SIZE) -> None:
        self._max = max_size
        self._buf = bytearray()
        self._parts: list[bytes] = []
        self._opcode = 0
        self._size = 0

    def feed(self, chunk: bytes) -> None:
        self._buf += chunk

    def next(self) -> Frame | None:
        """Next control frame or next COMPLETE message, otherwise None."""
        while True:
            decoded = decode_frame(self._buf, self._max)
            if decoded is None:
                # A frame announces ≤ max bytes: the buffer never exceeds max + header.
                return None
            frame, consumed = decoded
            del self._buf[:consumed]
            if frame.opcode >= OP_CLOSE:  # control: never fragmented
                if len(frame.payload) > _MAX_CONTROL_PAYLOAD:
                    raise FrameError(CLOSE_PROTOCOL_ERROR, "control frame too long")
                return frame
            if frame.opcode == OP_CONTINUATION:
                if not self._parts:
                    raise FrameError(CLOSE_PROTOCOL_ERROR, "continuation without a message")
            elif self._parts:
                raise FrameError(CLOSE_PROTOCOL_ERROR, "new message before the previous one ended")
            else:
                self._opcode = frame.opcode
            self._size += len(frame.payload)
            if self._size > self._max:
                raise FrameError(CLOSE_TOO_BIG, f"message over {self._max} bytes")
            self._parts.append(frame.payload)
            if len(self._parts) > _MAX_FRAGMENTS:
                raise FrameError(CLOSE_TOO_BIG, f"message in over {_MAX_FRAGMENTS} fragments")
            if frame.fin:
                message = Frame(self._opcode, b"".join(self._parts))
                self._parts, self._size = [], 0
                return message
