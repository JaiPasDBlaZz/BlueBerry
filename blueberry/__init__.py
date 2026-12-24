# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""BlueBerry — root addon. register/unregister orchestration.

The only place that assembles and injects the objects (config, transport, engine).

Note: imports that touch bpy are done *inside* functions (register, etc.),
not at module level, so that `import blueberry.transport...` stays
possible outside Blender (tests). Only `transport/` and `core/` are imported at the top
(they never import bpy).
"""

from __future__ import annotations

import sys


def _purge_cached_submodules() -> None:
    """Forget cached submodules so that re-execution reloads all the code.

    Updating the extension without restarting Blender: if it is reinstalled while
    it was disabled, Blender re-executes this file (`importlib.reload`) without
    clearing `sys.modules` (it only does so for an enabled extension). The imports
    below and those of `register()` would then pick up the OLD submodules:
    old code running, mixed with the new, until restart. No effect on the first
    import (no submodule loaded yet).

    `reload` keeps the package namespace: the submodule attributes must also be
    removed from it, otherwise `from . import x` would find them there without reimporting.
    """
    prefix = __name__ + "."
    namespace = globals()
    for name in [name for name in sys.modules if name.startswith(prefix)]:
        module = sys.modules.pop(name, None)
        child = name[len(prefix) :]
        if "." not in child and namespace.get(child) is module:
            del namespace[child]


_purge_cached_submodules()

from typing import TYPE_CHECKING  # noqa: E402 - after the purge, see above

from .core.integration import load_integration  # noqa: E402
from .core.logging import get_logger, setup_logging  # noqa: E402
from .transport.server import WebSocketTransport  # noqa: E402

if TYPE_CHECKING:
    from .bridge.commands import CommandExecutor
    from .bridge.engine import Engine

log = get_logger(__name__)

_transport: WebSocketTransport | None = None
_engine: Engine | None = None
_executor: CommandExecutor | None = None
# Why this add-on stands down (core/coexist.py): only its preferences are registered then.
_stood_down: str | None = None


def _classes() -> tuple[type, ...]:
    from . import network_panel, operators, preferences

    integration = load_integration()
    return (
        preferences.BridgeAddonPreferences
        if integration is None
        else integration.preferences_class(),
        *operators.CLASSES,
        *(() if integration is None else integration.classes()),
        network_panel.VIEW3D_PT_bcb_network,
    )


def register() -> None:
    """Assemble and start the addon. Robust: never freezes Blender."""
    import time

    import bpy

    from . import ui

    started = time.monotonic()
    reason = _make_room()
    if reason is not None:
        _register_stood_down(reason)
        return
    for cls in _classes():
        bpy.utils.register_class(cls)
    _start_bridge()
    ui.register()
    integration = load_integration()
    if integration is not None:
        integration.register()
    log.info("register finished in %.2fs", time.monotonic() - started)


def unregister() -> None:
    """Strict reverse teardown. Robust even if register partially failed."""
    import time

    from . import ui

    global _stood_down

    started = time.monotonic()
    if _stood_down is not None:
        _stood_down = None
        _safe_unregister_class(_classes()[0])
        return
    integration = load_integration()
    if integration is not None:
        try:
            integration.unregister()
        except (AttributeError, ValueError):
            pass
    ui.unregister()
    _stop_bridge()
    for cls in reversed(_classes()):
        _safe_unregister_class(cls)
    log.info("addon disabled in %.2fs", time.monotonic() - started)


def _make_room() -> str | None:
    """Why this add-on must not run next to the other enabled ones, None if it runs.

    A running add-on that must give way is asked to stand down here.
    """
    import bpy

    from .core import coexist

    verdict = coexist.settle(
        __name__,
        load_integration() is not None,
        bpy.context.preferences.addons.keys(),
        sys.modules,
    )
    if verdict.reason is not None:
        return verdict.reason
    for ask in verdict.ask:
        try:
            ask(f"{coexist.label(__name__)} is enabled and holds this bridge now")
        except Exception:  # noqa: BLE001 - another add-on must never stop this one
            log.exception("another add-on could not stand down")
    return None


def _register_stood_down(reason: str) -> None:
    """Register the preferences alone: they say why nothing else is there."""
    global _stood_down

    import bpy

    _stood_down = reason
    bpy.utils.register_class(_classes()[0])
    log.warning("not started: %s", reason)


def stand_down(reason: str) -> None:
    """Stop everything and keep the preferences alone. Called by the add-on that takes over
    (core/coexist.py), never by Blender."""
    if _stood_down is not None:
        return
    unregister()
    _register_stood_down(reason)


def stood_down_reason() -> str | None:
    """Why this add-on does nothing, for its preferences. None while it runs."""
    return _stood_down


def _start_bridge() -> None:
    """Config -> executor -> transport -> engine. The bridge's only assembly point."""
    global _transport, _engine, _executor

    from . import preferences
    from .bridge.commands import CommandExecutor
    from .bridge.engine import Engine
    from .bridge.modes import modes_schema
    from .ui import input_overlay

    config = preferences.read_config()
    setup_logging(config.log_level)
    executor = CommandExecutor(
        config.command_auto_mode,
        on_executed=input_overlay.push_command_result,
        allow_scripts=config.allow_scripts,
    )
    _executor = executor
    _transport = WebSocketTransport(config, modes_schema(), ops=executor.ops)
    integration = load_integration()
    if integration is not None:
        integration.connect(_transport)
    _transport.start()
    _engine = Engine(config, _transport, executor)
    _engine.install()


def _stop_bridge() -> None:
    """Reverse of `_start_bridge`. Idempotent."""
    global _transport, _engine, _executor

    _executor = None
    if _engine is not None:
        _engine.uninstall()
        _engine = None
    if _transport is not None:
        _transport.stop()
        _transport = None


def server() -> WebSocketTransport | None:
    """The running server, None while the bridge is stopped. It is replaced by a new one each
    time the server restarts: ask again instead of keeping it."""
    return _transport


def allow_scripts(allowed: bool) -> None:
    """The “Allow clients to run scripts” preference changed: no restart needed."""
    if _executor is not None:
        _executor.allow_scripts(allowed)


def restart_server() -> None:
    """Restart the bridge with the current config (preferences changed, debug)."""
    _stop_bridge()
    _start_bridge()


def stop_server() -> None:
    """Stop the bridge without disabling the addon (debug)."""
    _stop_bridge()


def server_status() -> dict[str, object]:
    """Server state for the Network panel (safe defaults if it does not exist)."""
    transport = _transport
    if transport is None:
        return {"active": False, "host": "localhost", "port": 17112, "clients": 0}
    return {
        "active": transport.is_active,
        "host": transport.host,
        "port": transport.port,
        "clients": transport.client_count,
    }


def _safe_unregister_class(cls: type) -> None:
    import bpy

    try:
        bpy.utils.unregister_class(cls)
    except (RuntimeError, ValueError):
        pass
