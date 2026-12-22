# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""End-to-end test + bench of the bridge in a real Blender (no UI).

    python tools/bench_blender.py

Runs itself in an isolated Blender (see isolated_blender.py; BLENDER_BIN to choose it).

Enables the addon from this repository, then runs the engine loop by hand (with
`-b`, Blender does not run timers) while a client thread talks to the server
as the Stream Deck plugin would. Checks the responses and
measures the round-trip latency of a command depending on the transport used.

Exit code 0 if all checks pass.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import statistics
import struct
import sys
import threading
import time
import traceback
from pathlib import Path

if "--python" not in sys.argv:  # not in Blender yet
    from isolated_blender import run_script

    sys.exit(run_script(__file__))

import bpy  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blueberry as addon  # noqa: E402

PORT = 0  # a free one, known once the server listens (`main`)
N = 200
results: dict[str, object] = {}
failures: list[str] = []


def check(cond: bool, label: str) -> None:
    if not cond:
        failures.append(label)
        print(f"FAILED: {label}")


# --- mini WS client ---------------------------------------------------------------


class Ws:
    def __init__(self, path: str) -> None:
        self.s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall(
            f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.s.recv(1)
        assert b" 101 " in head
        self.buf = b""

    def send(self, obj: object) -> None:
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(data)
        header = bytes([0x81]) + (
            bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n)
        )
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.s.sendall(header + mask + body)

    def recv(self) -> dict:
        while True:
            if len(self.buf) >= 2:
                n = self.buf[1] & 0x7F
                off = 2
                if n == 126:
                    n = struct.unpack("!H", self.buf[2:4])[0]
                    off = 4
                elif n == 127:
                    n = struct.unpack("!Q", self.buf[2:10])[0]
                    off = 10
                if len(self.buf) >= off + n:
                    opcode = self.buf[0] & 0x0F
                    payload, self.buf = self.buf[off : off + n], self.buf[off + n :]
                    if opcode == 0x1:
                        return json.loads(payload)
                    continue
            chunk = self.s.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk

    def recv_type(self, kind: str) -> dict:
        while True:
            msg = self.recv()
            if msg.get("type") == kind:
                return msg


def ms(samples: list[float]) -> str:
    samples = sorted(samples)
    p95 = samples[int(len(samples) * 0.95) - 1]
    return f"median {statistics.median(samples) * 1000:.2f} ms, p95 {p95 * 1000:.2f} ms"


# --- client scenario ----------------------------------------------------------------


def client() -> None:
    try:
        _client()
    except Exception:  # noqa: BLE001
        failures.append("exception client:\n" + traceback.format_exc())


def _post(conn: http.client.HTTPConnection, op: str, params: dict) -> tuple[int, dict]:
    conn.request("POST", "/command", json.dumps({"op": op, "params": params}),
                 {"Content-Type": "application/json"})
    resp = conn.getresponse()
    return resp.status, json.loads(resp.read())


def _client() -> None:
    # 1. HTTP keep-alive vs new connection, same op.
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
    status, body = _post(conn, "property.get", {"path": "scene.render.fps"})
    check(status == 200 and body["result"]["value"] == 24, f"property.get ({body})")
    samples = []
    for _ in range(N):
        t0 = time.perf_counter()
        _post(conn, "property.get", {"path": "mode"})
        samples.append(time.perf_counter() - t0)
    results["HTTP keep-alive"] = ms(samples)
    conn.close()

    samples = []
    for _ in range(N):
        t0 = time.perf_counter()
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
        body = json.dumps({"op": "property.get", "params": {"path": "mode"}})
        c.request("POST", "/command", body,
                  {"Content-Type": "application/json", "Connection": "close"})
        c.getresponse().read()
        c.close()
        samples.append(time.perf_counter() - t0)
    results["HTTP new connection"] = ms(samples)

    # 2. ISO paths: index, keys, bpy.data, write.
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
    _, body = _post(conn, "property.get", {"path": 'bpy.data.objects["Cube"].location[2]'})
    check(body["result"]["value"] == 0.0, f"bpy.data + index ({body})")
    _, body = _post(conn, "property.set", {"path": "active_object.location[2]", "value": 1.5})
    check(body.get("status") == "ok" and body["result"]["value"] == 1.5, f"set index ({body})")
    _, body = _post(conn, "property.get", {"path": "active_object"})
    check(body["result"]["value"]["path"] == "bpy.data.objects['Cube']", f"ref ID ({body})")
    _, body = _post(conn, "query.paths", {"paths": ["mode", "space_data.shading.type", "nope"]})
    vals = body["result"]["values"]
    check(vals == {"mode": "OBJECT", "space_data.shading.type": "SOLID", "nope": None},
          f"query.paths ({vals})")
    conn.request("GET", "/objects")
    objects = json.loads(conn.getresponse().read())["result"]
    check(any(o["name"] == "Cube" and o["active"] for o in objects["objects"]), "GET /objects")
    conn.request("GET", "/brushes")
    brushes = json.loads(conn.getresponse().read())["result"]
    check(brushes["count"] > 50, f"GET /brushes ({brushes['count']})")
    results["brushes"] = brushes["count"]

    # 3. watch + commands + deltas.
    ws = Ws("/")
    check(ws.recv_type("welcome")["protocol_version"] == "0.1", "WS: welcome")
    ws.send({"type": "watch", "id": 1, "paths": ["mode", "scene.frame_current",
                                                   "area.ui_type", "active_object.name"]})
    check(ws.recv_type("result")["status"] == "ok", "WS: watch")
    state = ws.recv_type("state")["values"]
    check(state == {"mode": "OBJECT", "scene.frame_current": 1, "area.ui_type": "VIEW_3D",
                    "active_object.name": "Cube"}, f"WS: state ({state})")
    ws.send({"type": "command", "id": 2, "op": "property.set",
             "params": {"path": "scene.frame_current", "value": 42}})
    res = ws.recv()
    check(res.get("type") == "result" and res.get("id") == 2, f"WS: result first ({res})")
    changes = ws.recv_type("changes")["values"]
    check(changes == {"scene.frame_current": 42}, f"WS: delta only ({changes})")

    samples = []
    for i in range(N):
        t0 = time.perf_counter()
        ws.send({"type": "command", "id": 100 + i, "op": "property.get",
                 "params": {"path": "mode"}})
        ws.recv_type("result")
        samples.append(time.perf_counter() - t0)
    results["WebSocket"] = ms(samples)

    # 4. Expired command: never run after the fact (see Addon Blender#5).
    hold.set()
    ws.send({"type": "command", "id": 999, "op": "property.set",
             "params": {"path": "scene.frame_current", "value": 7}})
    expired = ws.recv_type("result")
    check(expired["code"] == 503, f"expired command -> 503 ({expired})")
    hold.clear()
    time.sleep(0.2)
    ws.send({"type": "command", "id": 1000, "op": "property.get",
             "params": {"path": "scene.frame_current"}})
    check(ws.recv_type("result")["result"]["value"] == 42, "expired command not run")

    # 5. Raw bpy paths: effective brush (unified setting), active tool, refused call.
    ws.send({"type": "command", "id": 2000, "op": "mode.set", "params": {"mode": "SCULPT"}})
    check(ws.recv_type("result")["status"] == "ok", "mode.set SCULPT")
    ws.send({"type": "command", "id": 2001, "op": "property.adjust",
             "params": {"path": "tool_settings.sculpt.unified_paint_settings.size", "delta": 5}})
    adj = ws.recv_type("result")
    ok = adj.get("status") == "ok" and adj["result"]["value"] == adj["result"]["previous"] + 5
    check(ok, f"property.adjust unified_paint_settings.size ({adj})")
    ws.send({"type": "command", "id": 2002, "op": "property.adjust",
             "params": {"path": "tool_settings.sculpt.brush.size", "delta": 10}})
    adj = ws.recv_type("result")
    check(adj.get("status") == "ok", f"property.adjust brush.size ({adj})")
    tool = "workspace.tools.from_space_view3d_mode(mode).idname"
    ws.send({"type": "command", "id": 2003, "op": "property.get", "params": {"path": tool}})
    got = ws.recv_type("result")["result"]["value"]
    check(got == "builtin.brush", f"active tool via from_space_view3d_mode ({got})")
    ws.send({"type": "command", "id": 2004, "op": "property.get",
             "params": {"path": "scene.frame_set(1)"}})
    got = ws.recv_type("result")
    check(got["result"]["value"] is None, f"call not allowed -> null ({got})")


hold = threading.Event()


def main() -> None:
    global PORT
    from blueberry import preferences
    from blueberry.core.config import BridgeConfig

    # Free port: disturbs neither a Blender open on the default port nor another run.
    preferences.read_config = lambda: BridgeConfig(host="127.0.0.1", port=0)
    addon.register()
    engine = addon._engine
    server = addon._transport
    assert engine is not None and server is not None
    started = time.monotonic()
    while not server.is_active:
        if time.monotonic() - started > 3:
            print("server not started")
            os._exit(2)
        time.sleep(0.01)
    PORT = server.port

    # Shortens the expiry delay for scenario 4.
    from blueberry.transport import server as server_mod

    server_mod._COMMAND_TIMEOUT = 0.5

    t = threading.Thread(target=client, daemon=True)
    t.start()
    ticks = 0
    tick_cost = []
    deadline = time.monotonic() + 60
    while t.is_alive() and time.monotonic() < deadline:
        if hold.is_set():  # simulates a busy main thread (render, import…)
            time.sleep(0.8)
            hold.clear()
            continue
        t0 = time.perf_counter()
        interval = engine.tick()
        tick_cost.append(time.perf_counter() - t0)
        ticks += 1
        time.sleep(interval)
    t.join(timeout=1)

    # Cost of an idle tick (nothing to run, nothing to re-read) and of a full read.
    engine.tick()
    t0 = time.perf_counter()
    for _ in range(10000):
        engine._run_commands()
        engine._maybe_publish(engine._last_read + 0.001, 0)
    results["idle tick"] = f"{(time.perf_counter() - t0) / 10000 * 1e6:.2f} µs"
    from blueberry.context import resolve

    watch = ["mode", "scene.frame_current", "active_object.name", "active_object.location",
             "tool_settings.use_snap", "space_data.shading.type", "area.ui_type",
             "workspace.tools.from_space_view3d_mode(mode).idname"]
    t0 = time.perf_counter()
    for _ in range(1000):
        resolve.read_many(watch)
    results["8 observed paths"] = f"{(time.perf_counter() - t0) / 1000 * 1e6:.1f} µs"
    addon.unregister()
    results["ticks during the scenario"] = ticks
    print("\n=== Bench ===")
    for k, v in results.items():
        print(f"{k:32s} {v}")
    print(f"\n{len(failures)} failure(s)")
    for f in failures:
        print(" -", f)
    sys.stdout.flush()
    os._exit(1 if failures else 0)


bpy.app.timers  # noqa: B018 - forces the full bpy import before the addon
main()
