# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Engine tests (single main-thread loop) with a fake `bpy`."""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from blueberry.core.config import BridgeConfig


def _fake_bpy() -> types.ModuleType:
    bpy = types.ModuleType("bpy")
    app = types.SimpleNamespace(
        timers=types.SimpleNamespace(is_registered=lambda _f: False, register=None),
        handlers=types.SimpleNamespace(
            persistent=lambda f: f, depsgraph_update_post=[], load_post=[]
        ),
    )
    bpy.app = app  # type: ignore[attr-defined]
    bpy.context = types.SimpleNamespace(mode="OBJECT")  # type: ignore[attr-defined]
    handlers = types.ModuleType("bpy.app.handlers")
    handlers.persistent = lambda f: f  # type: ignore[attr-defined]
    return bpy, handlers


@pytest.fixture
def engine_mod(monkeypatch: pytest.MonkeyPatch) -> Any:
    bpy, handlers = _fake_bpy()
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setitem(sys.modules, "bpy.app", bpy.app)
    monkeypatch.setitem(sys.modules, "bpy.app.handlers", handlers)
    sys.modules.pop("blueberry.bridge.engine", None)
    from blueberry.bridge import engine

    yield engine
    sys.modules.pop("blueberry.bridge.engine", None)


class _Pending:
    def __init__(self, op: str, cancelled: bool = False) -> None:
        self.op, self.params, self.cancelled = op, {}, cancelled
        self.result: dict | None = None

    def resolve(self, result: dict) -> None:
        self.result = result


class _Transport:
    def __init__(self) -> None:
        self.commands: list[_Pending] = []
        self.published: list[dict[str, Any]] = []
        self.watched_paths: frozenset[str] = frozenset()
        self.client_count = 0
        self.refresh = False

    def drain_commands(self) -> list[_Pending]:
        out, self.commands = self.commands, []
        return out

    def publish(self, values: dict[str, Any]) -> None:
        self.published.append(values)

    def consume_refresh(self) -> bool:
        refresh, self.refresh = self.refresh, False
        return refresh


class _Executor:
    def __init__(self) -> None:
        self.ran: list[str] = []

    def execute(self, op: str, params: dict) -> dict:
        self.ran.append(op)
        return {"status": "ok", "code": 200, "op": op}


def _make(engine_mod: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, _Transport, _Executor]:
    state = {"values": {"mode": "OBJECT"}, "reads": 0}

    def read_many(paths: Any) -> dict:
        state["reads"] += 1
        return {p: state["values"].get(p) for p in paths}

    monkeypatch.setattr(engine_mod.resolve, "read_many", read_many)
    transport, executor = _Transport(), _Executor()
    eng = engine_mod.Engine(BridgeConfig(), transport, executor)
    eng.state = state  # test access
    return eng, transport, executor


def test_nothing_is_read_when_nobody_watches(
    engine_mod: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    eng, transport, _ = _make(engine_mod, monkeypatch)
    eng.mark_dirty()
    eng.tick()
    assert eng.state["reads"] == 0
    assert transport.published == []


def test_cancelled_command_is_skipped(engine_mod: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    eng, transport, executor = _make(engine_mod, monkeypatch)
    expired, live = _Pending("mode.set", cancelled=True), _Pending("brush.activate")
    transport.commands = [expired, live]
    eng.tick()
    assert executor.ran == ["brush.activate"]
    assert expired.result is None and live.result is not None


def test_publishes_only_on_change(engine_mod: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    eng, transport, _ = _make(engine_mod, monkeypatch)
    transport.watched_paths = frozenset({"mode"})
    eng.tick()  # first tick: forced
    assert transport.published == [{"mode": "OBJECT"}]

    eng.mark_urgent()
    eng.tick()  # re-read but identical: nothing published
    assert len(transport.published) == 1

    eng.state["values"] = {"mode": "SCULPT"}
    eng.mark_urgent()
    eng.tick()
    assert transport.published[-1] == {"mode": "SCULPT"}


def test_refresh_forces_a_publication(engine_mod: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A new client (refresh) must receive the state even if it did not change."""
    eng, transport, _ = _make(engine_mod, monkeypatch)
    transport.watched_paths = frozenset({"mode"})
    eng.tick()
    transport.refresh = True
    eng.tick()
    assert len(transport.published) == 2


def test_dirty_events_are_throttled(engine_mod: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    eng, transport, _ = _make(engine_mod, monkeypatch)
    transport.watched_paths = frozenset({"mode"})
    eng.tick()
    reads = eng.state["reads"]
    for _ in range(10):  # depsgraph burst within the same interval
        eng.mark_dirty()
        eng.tick()
    assert eng.state["reads"] - reads <= 1


def test_tick_interval_adapts(engine_mod: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    eng, transport, _ = _make(engine_mod, monkeypatch)
    cfg = BridgeConfig()
    assert eng.tick() == cfg.tick_idle
    transport.client_count = 1
    assert eng.tick() == cfg.tick_active
    transport.client_count = 0
    transport.commands = [_Pending("mode.set")]
    assert eng.tick() == cfg.tick_active  # grace period after a command


def test_tick_never_raises(engine_mod: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    eng, transport, executor = _make(engine_mod, monkeypatch)

    def boom(op: str, params: dict) -> dict:
        raise RuntimeError("bpy blew up")

    executor.execute = boom  # type: ignore[method-assign]
    transport.commands = [_Pending("x")]
    assert eng.tick() > 0


def test_uninstall_unregisters_the_timer(
    engine_mod: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Blender compares timers by identity: a new bound method is another timer."""
    registered: list[Any] = []
    timers = types.SimpleNamespace(
        is_registered=lambda f: any(f is r for r in registered),
        register=lambda f, **_kw: registered.append(f),
        unregister=lambda f: registered.remove(f),
    )
    monkeypatch.setattr(engine_mod.bpy.app, "timers", timers)
    monkeypatch.setattr(engine_mod.Engine, "subscribe", lambda _self: None)
    eng, _, _ = _make(engine_mod, monkeypatch)
    eng.install()
    eng.install()
    assert len(registered) == 1
    eng.uninstall()
    assert registered == []
