# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Network server: dedicated thread + asyncio loop. NEVER imports bpy.

A single port for everything: HTTP/1.1 (keep-alive) and WebSocket.

Thread boundary (see docs/ARCHITECTURE.md):
- inbound: commands (HTTP or WS) go into a `queue.Queue` that the engine
  drains on the main thread; the result comes back through `call_soon_threadsafe`;
- outbound: the engine publishes the last state read (`publish`); each client has its
  own send task which, when woken, computes what THIS client must receive since
  the last known state. A slow client skips intermediate states but always receives
  the most recent one, and never slows the others down.
"""

from __future__ import annotations

import asyncio
import errno
import json
import queue
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Any

from ..core.logging import get_logger
from ..transport import deck, protocol, security, ws_framing
from ..transport.http_routes import Binary, HttpRouter, error, status_line

if TYPE_CHECKING:
    from collections.abc import Callable

    from ..core.config import BridgeConfig

log = get_logger(__name__)

_QUEUE_MAXSIZE = 256
_JOIN_TIMEOUT = 1.0  # safety net: a normal shutdown returns within a few ms
_COMMAND_TIMEOUT = 5.0  # beyond that, the command is cancelled (never run after the fact)
_HEADER_READ_TIMEOUT = 10.0  # first request of a connection
_KEEPALIVE_IDLE = 30.0  # idle persistent HTTP connection -> closed
_MAX_BODY = 1 << 20
_DRAIN_TIMEOUT = 1.0
# Messages waiting for a client that does not read them: beyond that, it is disconnected.
_MAX_OUTBOX = 64 << 20

_ADDR_UNAVAILABLE_ERRNOS = frozenset(
    code
    for code in (
        getattr(errno, "EADDRNOTAVAIL", None),
        getattr(errno, "EAFNOSUPPORT", None),
        getattr(errno, "WSAEADDRNOTAVAIL", None),
        getattr(errno, "WSAEAFNOSUPPORT", None),
    )
    if code is not None
)
_ADDR_IN_USE_ERRNOS = frozenset(
    code
    for code in (getattr(errno, "EADDRINUSE", None), getattr(errno, "WSAEADDRINUSE", None))
    if code is not None
)
_IPV4_LOOPBACK = "127.0.0.1"


class PendingCommand:
    """Command waiting to run on the main thread (see core.types).

    `on_result` is called on the server loop. `cancelled` is set by the server
    (timeout) and read by the engine before running; `started` is set by the engine: a
    command that runs for a long time (script) is not reported as timed out.
    """

    __slots__ = ("op", "params", "cancelled", "started", "_loop", "_on_result")

    def __init__(
        self,
        op: str,
        params: dict[str, Any],
        loop: asyncio.AbstractEventLoop,
        on_result: Callable[[dict[str, Any]], None],
    ) -> None:
        self.op = op
        self.params = params
        self.cancelled = False
        self.started = False
        self._loop = loop
        self._on_result = on_result

    def resolve(self, result: dict[str, Any]) -> None:
        """THREAD: main. Wakes the server up with the result."""
        if self.cancelled:
            return
        try:
            self._loop.call_soon_threadsafe(self._settle, result)
        except RuntimeError:  # loop closed (shutting down)
            pass

    def _settle(self, result: dict[str, Any]) -> None:
        if not self.cancelled:
            self.cancelled = True  # resolved: a timeout expiring afterwards does nothing
            self._on_result(result)


class _WsClient:
    """A WebSocket connection and its send task.

    Two queues: `_outbox` (welcome, results, pongs: sent in order) and a
    “state pending” flag; on each wake-up the task empties the outbox THEN computes
    the state to send from the hub's last state (natural coalescing). A command
    result is thus always sent before the state changes it caused.
    """

    def __init__(
        self,
        hub: WebSocketTransport,
        writer: asyncio.StreamWriter,
    ) -> None:
        self.hub = hub
        self.writer = writer
        self.paths: tuple[str, ...] = ()  # observed paths
        # “Add to deck”: announced slots (None: never) and announcement time.
        self.slots: list[dict[str, Any]] | None = None
        self.slots_at = 0.0
        # Server → client requests (`deck_add`) waiting for their `result`.
        self.waiting: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._outbox: deque[bytes] = deque()
        self._outbox_size = 0
        self._wake = asyncio.Event()
        self._state_pending = False
        self._seq = 0
        self._last: dict[str, Any] | None = None  # last values sent
        self.last_seen = time.monotonic()

    # --- loop side (non-blocking) -----------------------------------------

    def push(self, frame: bytes) -> None:
        self._outbox_size += len(frame)
        if self._outbox_size > _MAX_OUTBOX:
            log.warning("WS client does not read its messages: disconnected")
            self._outbox.clear()
            self.writer.transport.abort()
            return
        self._outbox.append(frame)
        self._wake.set()

    def send_json(self, message: bytes) -> None:
        self.push(ws_framing.encode_text_frame(message))

    def state_changed(self) -> None:
        self._state_pending = True
        self._wake.set()

    def reset_state(self) -> None:
        """The next send will be a full state (`state`)."""
        self._last = None
        self.state_changed()

    # --- send task -------------------------------------------------------

    async def run_sender(self) -> None:
        try:
            while True:
                await self._wake.wait()
                self._wake.clear()
                while self._outbox:
                    frame = self._outbox.popleft()
                    self._outbox_size -= len(frame)
                    self.writer.write(frame)
                if self._state_pending:
                    self._state_pending = False
                    state = self._build_state()
                    if state is not None:
                        self.writer.write(state)
                await self.writer.drain()
        except (OSError, ConnectionError):
            self.writer.close()  # peer gone: the read loop ends too
        except Exception:  # noqa: BLE001 - a client left without its messages must reconnect
            log.exception("cannot send to the WS client: disconnected")
            self.writer.close()

    def _next_seq(self) -> int:
        seq, self._seq = self._seq, self._seq + 1
        return seq

    def _build_state(self) -> bytes | None:
        values = self.hub.values
        if not self.paths or any(p not in values for p in self.paths):
            return None  # the engine has not read a newly observed path yet
        current = {p: values[p] for p in self.paths}
        if self._last is None:
            self._last = current
            return ws_framing.encode_text_frame(
                protocol.message("state", seq=self._next_seq(), values=current)
            )
        changed = {p: v for p, v in current.items() if self._last.get(p, _MISSING) != v}
        if not changed:
            return None
        self._last = current
        return ws_framing.encode_text_frame(
            protocol.message("changes", seq=self._next_seq(), values=changed)
        )

    async def close(self, code: int) -> None:
        try:
            self.writer.write(ws_framing.encode_close_frame(code))
            await asyncio.wait_for(self.writer.drain(), timeout=0.2)
        except (OSError, ConnectionError, TimeoutError):
            pass
        self.writer.close()


_MISSING = object()


class WebSocketTransport:
    """Implements `core.types.Transport`: HTTP + WS on a threaded asyncio loop."""

    def __init__(
        self,
        config: BridgeConfig,
        modes_schema: dict[str, Any] | None = None,
        ops: tuple[str, ...] = (),
    ) -> None:
        self._config = config
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop_event: asyncio.Event | None = None
        self._active = False
        self._bound_port: int | None = None
        self._clients: set[_WsClient] = set()
        self._conn_tasks: set[asyncio.Task[None]] = set()
        self._commands: queue.Queue[PendingCommand] = queue.Queue(maxsize=_QUEUE_MAXSIZE)
        # Last state published by the engine (read by the send tasks, server thread).
        self.values: dict[str, Any] = {}
        # Read by the engine (main thread): atomic assignments, never mutated.
        self._watched: frozenset[str] = frozenset()
        self._deck_slots: tuple[dict[str, Any], ...] = ()
        self._deck_seq = 0
        self._refresh = False
        self._policy = security.AccessPolicy.for_server(config.host, config.allowed_origins)
        self._refused_logged: set[str] = set()
        self._http = HttpRouter(
            dispatch_op=self._dispatch_op,
            modes_schema=modes_schema,
            ops=ops,
        )

    # --- public API (main thread) ----------------------------------------

    def start(self) -> None:
        """Start the thread + the loop. Non-blocking."""
        if self._thread is not None:
            return
        self._loop = asyncio.new_event_loop()
        # Created here: `stop()` can come before the thread has started.
        self._stop_event = asyncio.Event()
        self._thread = threading.Thread(target=self._run, name="bcb-server", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop cleanly. Idempotent."""
        loop, thread = self._loop, self._thread
        if loop is not None and self._stop_event is not None:
            try:
                loop.call_soon_threadsafe(self._stop_event.set)
            except RuntimeError:  # loop already closed (port in use…)
                pass
        if thread is not None:
            started = time.monotonic()
            thread.join(timeout=_JOIN_TIMEOUT)
            if thread.is_alive():
                log.warning("the server thread did not stop in time")
            else:
                log.info("server stopped in %.3fs", time.monotonic() - started)
        self._thread = None
        self._loop = None
        self._active = False

    def drain_commands(self) -> list[PendingCommand]:
        """Drain the command queue. THREAD-SAFE; ~100×/s, the empty case is immediate."""
        commands: list[PendingCommand] = []
        while True:
            try:
                commands.append(self._commands.get_nowait())
            except queue.Empty:
                return commands

    def publish(self, values: dict[str, Any]) -> None:
        """Store the last state read. THREAD-SAFE."""
        loop = self._loop
        if loop is None or not self._active:
            return
        try:
            loop.call_soon_threadsafe(self._accept_state, values)
        except RuntimeError:
            pass

    def consume_refresh(self) -> bool:
        refresh, self._refresh = self._refresh, False
        return refresh

    @property
    def deck_slots(self) -> tuple[dict[str, Any], ...]:
        """“Add to deck” slots announced by the plugins (main thread)."""
        return self._deck_slots

    def deck_add(
        self, item: dict[str, Any], slot: str | None = None, timeout: float = 3.0
    ) -> dict[str, Any]:
        """Send a `deck_add` to the plugin and wait for its acknowledgement. THREAD: main.

        Blocks at most `timeout` s (the server loop runs on its own thread).
        Returns the plugin's `result` envelope, or an error (503 without a plugin, 409 without
        a free slot, 404 unknown slot, 504 without a reply).
        """

        def pick() -> tuple[_WsClient | None, dict[str, Any]]:
            client, problem = deck.pick_client(self._announced(), slot)
            code = 503 if not self._announced() else 404 if slot else 409
            return client, error(code, problem or "", "deck_add")

        return self._ask_plugin("deck_add", pick, {"slot": slot, **item}, timeout)

    def profile_install(
        self, file: str, pages: list[int], timeout: float = 10.0
    ) -> dict[str, Any]:
        """Ask the plugin to show the pages `pages` of a profile in the Elgato app, and wait for
        its acknowledgement. THREAD: main, like `deck_add`."""

        def pick() -> tuple[_WsClient | None, dict[str, Any]]:
            announced = self._announced()
            missing = error(503, "no Stream Deck plugin connected", "profile_install")
            return (announced[0][0] if announced else None), missing

        return self._ask_plugin("profile_install", pick, {"file": file, "pages": pages}, timeout)

    def plugin_settings(
        self, changes: dict[str, Any] | None = None, timeout: float = 3.0
    ) -> dict[str, Any]:
        """Ask the plugin for its settings and its connected Stream Decks, after changing the
        settings `changes`. THREAD: main, like `deck_add`."""

        def pick() -> tuple[_WsClient | None, dict[str, Any]]:
            announced = self._announced()
            missing = error(503, "no Stream Deck plugin connected", "plugin_settings")
            return (announced[0][0] if announced else None), missing

        fields = {} if changes is None else {"set": changes}
        return self._ask_plugin("plugin_settings", pick, fields, timeout)

    @property
    def plugin_connected(self) -> bool:
        """A Stream Deck plugin announced itself (main thread)."""
        return bool(self._announced())

    def _ask_plugin(
        self,
        op: str,
        pick: Callable[[], tuple[_WsClient | None, dict[str, Any]]],
        fields: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        """Send a message to the client given by `pick` and wait for its `result`."""
        loop = self._loop
        if loop is None or not self._active:
            return error(503, "server inactive", op)
        future = asyncio.run_coroutine_threadsafe(self._ask(op, pick, fields, timeout), loop)
        try:
            return future.result(timeout + 1.0)
        except Exception:  # noqa: BLE001 - timeout or stopped loop: error response
            future.cancel()
            return error(504, "the Stream Deck plugin did not reply", op)

    async def _ask(
        self,
        op: str,
        pick: Callable[[], tuple[_WsClient | None, dict[str, Any]]],
        fields: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        client, problem = pick()
        if client is None:
            return problem
        self._deck_seq += 1
        msg_id = f"d{self._deck_seq}"
        assert self._loop is not None
        waiting: asyncio.Future[dict[str, Any]] = self._loop.create_future()
        client.waiting[msg_id] = waiting
        client.send_json(protocol.message(op, id=msg_id, **fields))
        try:
            reply = await asyncio.wait_for(waiting, timeout)
            return {"op": op, **reply}
        except TimeoutError:
            return error(504, "the Stream Deck plugin did not reply", op)
        finally:
            client.waiting.pop(msg_id, None)

    def _announced(self) -> list[tuple[_WsClient, list[dict[str, Any]]]]:
        clients = [c for c in self._clients if c.slots is not None]
        clients.sort(key=lambda c: c.slots_at, reverse=True)
        return [(c, c.slots or []) for c in clients]

    def _recompute_slots(self) -> None:
        self._deck_slots = deck.all_slots(self._announced())

    @property
    def watched_paths(self) -> frozenset[str]:
        return self._watched

    @property
    def client_count(self) -> int:
        return len(self._clients)

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def host(self) -> str:
        return self._config.host

    @property
    def port(self) -> int:
        """Port listened on: with port 0 (tests), the free one the system gave once active."""
        return self._bound_port or self._config.port

    # --- server loop -----------------------------------------------------

    def _run(self) -> None:
        assert self._loop is not None
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        except Exception:  # noqa: BLE001 - last-resort safety net
            log.exception("fatal error in the server loop")
        finally:
            self._loop.close()

    async def _main(self) -> None:
        assert self._stop_event is not None
        server = await self._bind()
        if server is None:
            return
        self._bound_port = _listening_port(server)
        self._active = True
        try:
            await self._stop_event.wait()
        finally:
            self._active = False
            self._bound_port = None
            for client in list(self._clients):
                await client.close(ws_framing.CLOSE_GOING_AWAY)
            self._clients.clear()
            for task in list(self._conn_tasks):
                task.cancel()
            server.close()
            try:
                await asyncio.wait_for(server.wait_closed(), timeout=_DRAIN_TIMEOUT)
            except TimeoutError:
                log.warning("wait_closed timed out — connections dropped")
            log.info("server stopped")

    async def _bind(self) -> asyncio.Server | None:
        """Open the listener; IPv4 fallback if `localhost` resolves to an unusable address."""
        host, port = self._config.host, self._config.port
        try:
            server = await asyncio.start_server(self._handle_connection, host, port)
        except OSError as exc:
            if host.strip().lower() != "localhost" or exc.errno not in _ADDR_UNAVAILABLE_ERRNOS:
                _log_bind_failure(host, port, exc)
                return None
            log.warning(
                "address %s:%s unavailable (%s) — IPv6 disabled? falling back to %s:%s",
                host, port, exc, _IPV4_LOOPBACK, port,
            )
            try:
                server = await asyncio.start_server(
                    self._handle_connection, _IPV4_LOOPBACK, port
                )
            except OSError as fallback_exc:
                _log_bind_failure(_IPV4_LOOPBACK, port, fallback_exc)
                return None
            log.info(
                "WS server started on ws://%s:%s (IPv4 fallback, reachable via ws://%s:%s)",
                _IPV4_LOOPBACK, _listening_port(server), host, _listening_port(server),
            )
            return server
        log.info("WS server started on ws://%s:%s (+ HTTP)", host, _listening_port(server))
        return server

    def _accept_state(self, values: dict[str, Any]) -> None:
        self.values = values
        for client in self._clients:
            client.state_changed()

    def _forget(self, client: _WsClient) -> None:
        self._clients.discard(client)
        self._recompute_watch()
        self._recompute_slots()
        for waiting in client.waiting.values():
            if not waiting.done():
                waiting.set_result(error(503, "Stream Deck plugin disconnected", "deck_add"))
        log.info("WS client disconnected (%d remaining)", len(self._clients))

    def _recompute_watch(self) -> None:
        self._watched = frozenset(path for client in self._clients for path in client.paths)
        self._refresh = True

    # --- commands --------------------------------------------------------

    def _enqueue(
        self, op: str, params: dict[str, Any], on_result: Callable[[dict[str, Any]], None]
    ) -> PendingCommand | None:
        """Queue an op for the main thread; None (+ 503 returned) if full."""
        assert self._loop is not None
        pending = PendingCommand(op, params, self._loop, on_result)
        handle = self._loop.call_later(_COMMAND_TIMEOUT, _expire, pending, on_result)
        pending._on_result = _cancel_timer_then(handle, on_result)
        try:
            self._commands.put_nowait(pending)
        except queue.Full:
            handle.cancel()
            pending.cancelled = True
            on_result(error(503, "command queue full", op))
            return None
        return pending

    async def _dispatch_op(self, op: str, params: dict[str, Any]) -> dict[str, Any]:
        """Op run on the main thread; waits for its envelope (or 503)."""
        loop = self._loop
        if loop is None or not self._active:
            return error(503, "server inactive", op)
        future: asyncio.Future[dict[str, Any]] = loop.create_future()

        def _settle(result: dict[str, Any]) -> None:
            if not future.done():
                future.set_result(result)

        self._enqueue(op, params, _settle)
        result = await future
        result.setdefault("op", op)
        return result

    # --- connections -----------------------------------------------------

    async def _handle_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._conn_tasks.add(task)
            task.add_done_callback(self._conn_tasks.discard)
        timeout = _HEADER_READ_TIMEOUT
        try:
            while True:
                raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout)
                timeout = _KEEPALIVE_IDLE
                request = ws_framing.parse_http_request(raw)
                if request is None:
                    return
                refusal = security.check_request(request.headers, self._policy)
                if refusal is not None:
                    if refusal not in self._refused_logged:
                        self._refused_logged.add(refusal)
                        log.warning("request refused (%s): %s %s", refusal, request.method,
                                    request.path)
                    await self._write_json(writer, 403, error(403, refusal), None, False)
                    return
                if request.is_websocket_upgrade():
                    await self._serve_websocket(request, reader, writer)
                    return
                if not await self._serve_http(request, reader, writer):
                    return
        except (
            TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            ConnectionError,
            OSError,
        ):
            pass
        finally:
            writer.close()

    async def _serve_http(
        self,
        request: ws_framing.HttpRequest,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> bool:
        """Serve a request. True if the connection stays open (keep-alive)."""
        cors = self._policy.cors_origin(request.headers.get("origin"))
        keep = request.keep_alive
        try:
            length = int(request.headers.get("content-length", "0") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > _MAX_BODY:
            await self._write_json(writer, 413, error(413, "invalid or too large body"),
                                   cors, False)
            return False
        body = await reader.readexactly(length) if length else b""
        if request.method == "OPTIONS":
            writer.write(ws_framing.build_http_response(
                "204 No Content", cors_origin=cors, keep_alive=keep,
                extra_headers="Allow: GET, POST, OPTIONS\r\n",
            ))
            await writer.drain()
            return keep
        code, payload = await self._http.handle(request, body)
        if isinstance(payload, Binary):
            writer.write(ws_framing.build_http_response(
                status_line(code), payload.data, content_type=payload.content_type,
                cors_origin=cors, keep_alive=keep,
            ))
            await writer.drain()
            return keep
        await self._write_json(writer, code, payload, cors, keep)
        return keep

    @staticmethod
    async def _write_json(
        writer: asyncio.StreamWriter,
        code: int,
        payload: dict[str, Any],
        cors: str | None,
        keep_alive: bool,
    ) -> None:
        """Chokepoint of all JSON responses: stamps `api_version`."""
        payload["api_version"] = protocol.API_VERSION
        writer.write(ws_framing.build_http_response(
            status_line(code), protocol.dumps(payload), cors_origin=cors, keep_alive=keep_alive
        ))
        await writer.drain()

    async def _serve_websocket(
        self,
        request: ws_framing.HttpRequest,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        writer.write(ws_framing.build_handshake_response(
            ws_framing.compute_accept_key(request.headers["sec-websocket-key"])
        ))
        client = _WsClient(self, writer)
        self._clients.add(client)
        self._recompute_watch()
        log.info("WS client connected (%d total)", len(self._clients))
        client.send_json(protocol.welcome())
        sender = asyncio.create_task(client.run_sender())
        heartbeat = asyncio.create_task(self._heartbeat(client))
        reading = asyncio.create_task(self._read_loop(client, reader))
        try:
            # The heartbeat may close a silent client: we do not wait for its read.
            await asyncio.wait({reading, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
            if reading.done() and isinstance(exc := reading.exception(), ws_framing.FrameError):
                log.info("WS client closed: %s", exc)
                await client.close(exc.code)
        finally:
            reading.cancel()
            heartbeat.cancel()
            sender.cancel()
            if client in self._clients:
                self._forget(client)

    async def _read_loop(self, client: _WsClient, reader: asyncio.StreamReader) -> None:
        messages = ws_framing.MessageReader()
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                return
            messages.feed(chunk)
            client.last_seen = time.monotonic()
            while (frame := messages.next()) is not None:
                if frame.opcode == ws_framing.OP_CLOSE:
                    await client.close(ws_framing.CLOSE_NORMAL)
                    return
                if frame.opcode == ws_framing.OP_PING:
                    client.push(ws_framing.encode_pong_frame(frame.payload))
                elif frame.opcode == ws_framing.OP_TEXT:
                    self._on_message(client, frame.payload)

    def _on_message(self, client: _WsClient, raw: bytes) -> None:
        """Client message: `watch` or `command`. Any error -> error message."""
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):  # RecursionError: nested too deeply
            client.send_json(protocol.message("error", error="invalid JSON"))
            return
        if not isinstance(msg, dict):
            client.send_json(protocol.message("error", error="JSON object expected"))
            return
        msg_id = msg.get("id")
        kind = msg.get("type")
        if kind == "watch":
            paths = protocol.parse_watch_paths(msg.get("paths"))
            if paths is None:
                result = error(400, f"paths: list of ≤ {protocol.MAX_WATCH_PATHS} paths")
            else:
                client.paths = tuple(paths)
                self._recompute_watch()
                client.reset_state()
                result = {"status": "ok", "code": 200, "result": {"paths": paths}}
            client.send_json(protocol.message("result", id=msg_id, op="watch", **result))
        elif kind == "command":
            op, params = msg.get("op"), msg.get("params", {})
            if not isinstance(op, str) or not op or not isinstance(params, dict):
                client.send_json(protocol.message(
                    "result", id=msg_id, **error(400, "op (str) and params (object) required")
                ))
                return

            def _reply(result: dict[str, Any]) -> None:
                result.setdefault("op", op)
                client.send_json(protocol.message("result", id=msg_id, **result))

            self._enqueue(op, params, _reply)
        elif kind == "deck_slots":
            slots = deck.parse_slots(msg.get("slots"))
            if slots is None:
                result = error(400, f"slots: list of ≤ {deck.MAX_SLOTS} {{id, free}}")
            else:
                client.slots, client.slots_at = slots, time.monotonic()
                self._recompute_slots()
                result = {"status": "ok", "code": 200, "result": {"slots": len(slots)}}
            client.send_json(protocol.message("result", id=msg_id, op="deck_slots", **result))
        elif kind == "result":
            # Acknowledgement of a server request (`deck_add`…); an unknown id is ignored.
            waiting = client.waiting.get(str(msg_id))
            if waiting is not None and not waiting.done():
                reply = {k: v for k, v in msg.items() if k not in ("type", "id")}
                waiting.set_result(reply)
        else:
            client.send_json(protocol.message(
                "error", id=msg_id,
                error=f"unknown type: {kind!r} (watch, command, deck_slots, result)",
            ))

    async def _heartbeat(self, client: _WsClient) -> None:
        """Periodic WS ping; closes if the client stays silent for 2 intervals."""
        interval = self._config.heartbeat_interval
        while True:
            await asyncio.sleep(interval)
            if time.monotonic() - client.last_seen > interval * 2:
                log.info("silent client (heartbeat) — closing")
                self._forget(client)  # before the close frame: no longer counted once received
                await client.close(ws_framing.CLOSE_NORMAL)
                return
            client.push(ws_framing.encode_ping_frame())


def _expire(pending: PendingCommand, on_result: Callable[[dict[str, Any]], None]) -> None:
    """Timeout: the command is cancelled BEFORE replying (never run afterwards)."""
    if pending.cancelled or pending.started:
        return
    pending.cancelled = True
    on_result(error(503, "timeout (Blender thread unavailable?)", pending.op))


def _cancel_timer_then(
    handle: asyncio.TimerHandle, on_result: Callable[[dict[str, Any]], None]
) -> Callable[[dict[str, Any]], None]:
    def settle(result: dict[str, Any]) -> None:
        handle.cancel()
        on_result(result)

    return settle


def _listening_port(server: asyncio.Server) -> int:
    port: int = server.sockets[0].getsockname()[1]
    return port


def _log_bind_failure(host: str, port: int, exc: OSError) -> None:
    if exc.errno in _ADDR_IN_USE_ERRNOS:
        reason = "port in use"
    elif exc.errno in _ADDR_UNAVAILABLE_ERRNOS:
        reason = "address unavailable"
    else:
        reason = "cannot listen"
    log.warning("%s on %s:%s (%s) — server not started", reason, host, port, exc)
