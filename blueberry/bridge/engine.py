# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender-side bridge engine: ONE loop on the main thread. THREAD: main.

On each tick (`bpy.app.timers`):

1. runs the received commands (never a command that expired on the client side);
2. re-reads the state IF something made it necessary: a command just ran,
   a client is waiting for a full state, a Blender event marked the state “dirty”
   (msgbus, depsgraph, view change under the mouse), or the periodic safety net;
3. publishes to the transport if the state changed.

Blender events read nothing: they set a flag. A burst of
`depsgraph_update_post` during a sculpt stroke thus costs at most one read per
`min_event_read_interval`. Nothing is read if no client observes anything.

Never raises (INV-7): every exception is logged, the loop goes on.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import bpy
from bpy.app.handlers import persistent

from ..context import areas, resolve
from ..core import pointer
from ..core.logging import get_logger

if TYPE_CHECKING:
    from ..bridge.commands import CommandExecutor
    from ..core.config import BridgeConfig
    from ..core.types import Transport

log = get_logger(__name__)

# After a command, the loop stays fast for a while: one key press often triggers
# others (key repeat, mouse wheel).
_ACTIVE_GRACE = 2.0

# msgbus triggers: they only mark the state dirty (the safety net catches the rest).
_MSGBUS_KEYS: tuple[tuple[str, str], ...] = (
    ("Object", "mode"),
    ("Scene", "frame_current"),
    ("LayerObjects", "active"),
    ("ToolSettings", "transform_pivot_point"),
    ("ToolSettings", "use_snap"),
    ("ToolSettings", "mesh_select_mode"),
    ("ToolSettings", "use_proportional_edit"),
    ("UnifiedPaintSettings", "size"),
    ("UnifiedPaintSettings", "strength"),
    ("Brush", "size"),
    ("Brush", "strength"),
    ("Paint", "brush"),
    ("Area", "ui_type"),  # editor type changed (3D View -> Geometry Nodes…)
    ("Window", "workspace"),  # workspace tab (Layout -> Animation…)
)

_engine: Engine | None = None


class Engine:
    """Single loop: commands -> read -> publish."""

    def __init__(
        self, config: BridgeConfig, transport: Transport, executor: CommandExecutor
    ) -> None:
        self._config = config
        self._transport = transport
        self._executor = executor
        self._msgbus_owner = object()
        self._unsubscribe_pointer: Any = None
        self._dirty = True
        self._urgent = False
        self._force = True
        self._last_read = 0.0
        self._last_command = 0.0
        self._last_values: dict[str, Any] | None = None
        # Blender finds a timer by identity, and `self.tick` is a new object on each access:
        # without this reference, the timer could never be unregistered.
        self._timer = self.tick

    # --- life cycle --------------------------------------------------------

    def install(self) -> None:
        """Subscriptions + timer. `persistent=True`: otherwise the timer dies when the
        startup file loads, right after register()."""
        global _engine
        _engine = self
        self.subscribe()
        self._unsubscribe_pointer = pointer.subscribe(self.mark_urgent)
        for handlers, fn in _app_handlers():
            if fn not in handlers:
                handlers.append(fn)
        if not bpy.app.timers.is_registered(self._timer):
            bpy.app.timers.register(self._timer, first_interval=0.0, persistent=True)

    def uninstall(self) -> None:
        global _engine
        if bpy.app.timers.is_registered(self._timer):
            bpy.app.timers.unregister(self._timer)
        for handlers, fn in _app_handlers():
            if fn in handlers:
                handlers.remove(fn)
        if self._unsubscribe_pointer is not None:
            self._unsubscribe_pointer()
            self._unsubscribe_pointer = None
        try:
            bpy.msgbus.clear_by_owner(self._msgbus_owner)
        except Exception:  # noqa: BLE001
            log.exception("msgbus unsubscribe failed")
        if _engine is self:
            _engine = None

    def subscribe(self) -> None:
        """(Re)subscribe msgbus (cleared on every .blend load)."""
        bpy.msgbus.clear_by_owner(self._msgbus_owner)
        for type_name, prop in _MSGBUS_KEYS:
            rna_type = getattr(bpy.types, type_name, None)
            if rna_type is None:
                continue
            try:
                bpy.msgbus.subscribe_rna(
                    key=(rna_type, prop),
                    owner=self._msgbus_owner,
                    args=(self,),
                    notify=_msgbus_notify,
                )
            except Exception:  # noqa: BLE001 - an unavailable key does not break the others
                log.debug("msgbus subscription not possible: %s.%s", type_name, prop)

    # --- signals (no reading here) ------------------------------------------

    def mark_dirty(self) -> None:
        self._dirty = True

    def mark_urgent(self) -> None:
        """View change under the mouse: re-read on the next tick, without the floor."""
        self._dirty = self._urgent = True

    def reload(self) -> None:
        """After loading a .blend: resubscribe and republish a full state."""
        self.subscribe()
        self._dirty = self._force = True

    # --- loop --------------------------------------------------------------

    def tick(self) -> float:
        """Blender timer. Returns the interval before the next tick. Never raises."""
        now = time.monotonic()
        try:
            ran = self._run_commands()
            if ran:
                self._last_command = now
            self._maybe_publish(now, ran)
        except Exception:  # noqa: BLE001 - INV-7
            log.exception("error in the bridge loop")
        if self._transport.client_count or now - self._last_command < _ACTIVE_GRACE:
            return self._config.tick_active
        return self._config.tick_idle

    def _run_commands(self) -> int:
        ran = 0
        for pending in self._transport.drain_commands():
            if pending.cancelled:  # the client already got a 503: NEVER run it
                continue
            pending.started = True
            pending.resolve(self._executor.execute(pending.op, pending.params))
            ran += 1
        return ran

    def _maybe_publish(self, now: float, ran: int) -> None:
        cfg = self._config
        refresh = self._transport.consume_refresh()
        since = now - self._last_read
        due = (
            ran
            or refresh
            or self._force
            or self._urgent
            or (self._dirty and since >= cfg.min_event_read_interval)
            or since >= cfg.safety_poll_interval
        )
        if not due:
            return
        force = refresh or self._force
        self._dirty = self._urgent = self._force = False
        self._last_read = now
        transport = self._transport
        paths = transport.watched_paths
        if not paths:
            self._last_values = None
            return  # nobody observes anything: no read
        wm = getattr(bpy.context, "window_manager", None)
        if wm is not None:
            areas.refresh_hovered(wm.windows)  # view changed without moving the mouse
        values = resolve.read_many(paths)
        if force or values != self._last_values:
            self._last_values = values
            transport.publish(values)


def _msgbus_notify(engine: Engine) -> None:
    """msgbus trampoline (subscribe_rna refuses a bound method)."""
    engine.mark_dirty()


@persistent
def _on_depsgraph_update(_scene: Any, _depsgraph: Any = None) -> None:
    if _engine is not None:
        _engine.mark_dirty()


@persistent
def _on_load_post(_filepath: Any = None, *_args: Any) -> None:
    if _engine is None:
        return
    try:
        _engine.reload()
    except Exception:  # noqa: BLE001 - INV-7
        log.exception("resubscription after load failed")


def _app_handlers() -> tuple[tuple[list[Any], Any], ...]:
    return (
        (bpy.app.handlers.depsgraph_update_post, _on_depsgraph_update),
        (bpy.app.handlers.load_post, _on_load_post),
    )
