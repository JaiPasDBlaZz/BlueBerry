# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Input capture (PASS_THROUGH modal) + overlay drawing (POST_PIXEL).

All the state is shared on the main thread (modal + draw callback).
NEVER imports transport/ or bridge/ (INV-UI-5).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from ..core import pointer
from ..core.editors import EDITOR_BY_UI_TYPE
from ..core.keys import os_key_label
from ..core.logging import get_logger
from ..ui import keymap_resolver

log = get_logger(__name__)

# --- Layout constants (v3: widened for the binding column) ----------------
PANEL_WIDTH = 360
MARGIN = 16
FONT_SIZE = 14
LINE_HEIGHT = 20
MAX_ENTRIES = 20
BG_ALPHA = 0.55
_PADDING = 8
_BINDING_COLUMN = int(PANEL_WIDTH * 0.40)  # start of the binding column (~40 %)
_NO_BINDING = "—"


@dataclass(frozen=True)
class InputEntry:
    """One overlay line: label (key/shortcut) + detail + origin.

    source : "key" (captured key), "bridge" (remote command OK),
             "bridgeerr" (remote command failed).
    """

    label: str  # e.g. "Ctrl+Z" (key) or "G" (resolved shortcut of a command)
    binding: str | None  # e.g. "ed.undo" or "mode ▸ SCULPT" or None
    source: str = "key"

# Noise events excluded from the display.
_IGNORED_TYPES = frozenset(
    {
        "MOUSEMOVE",
        "INBETWEEN_MOUSEMOVE",
        "TRACKPADPAN",
        "TRACKPADZOOM",
        "TIMER",
        "TIMER_REPORT",
        "WINDOW_DEACTIVATE",
    }
)

_MODIFIER_LABELS = {
    "LEFT_CTRL": "Ctrl",
    "RIGHT_CTRL": "Ctrl",
    "LEFT_SHIFT": "Shift",
    "RIGHT_SHIFT": "Shift",
    "LEFT_ALT": "Alt",
    "RIGHT_ALT": "Alt",
}
_KEY_LABELS = {"TAB": "Tab"}

# --- Shared state (main thread only) ---------------------------------------
_input_history: deque[InputEntry] = deque(maxlen=MAX_ENTRIES)
_draw_handle: object | None = None
_running = False
_enabled = True
_mouse: list[int] = [0, 0]  # mouse position in window coords (from the modal)
# Incremented on every (re)invocation: a leftover modal (not cancelled by
# Blender during a file load) cancels itself when a newer one
# starts. Avoids double capture.
_epoch = 0


# --- State API (used by the panel) -----------------------------------------


def is_running() -> bool:
    """True if the capture modal is running."""
    return _running


def is_enabled() -> bool:
    """True if the overlay is shown."""
    return _enabled


def set_enabled(value: bool) -> None:
    """Enable/disable the overlay display and redraw the viewports."""
    global _enabled
    _enabled = value
    _tag_redraw_view3d()


def install_draw_handler() -> None:
    """Register the POST_PIXEL draw handler (decoupled from the modal's life cycle).

    The draw handler is bound to the SpaceType and persists across file
    loads; we install it once at register, not in invoke() (otherwise it
    would leak when Blender cancels the modal during a .blend load).
    """
    global _draw_handle
    if _draw_handle is None:
        _draw_handle = bpy.types.SpaceView3D.draw_handler_add(
            _draw_callback, (), "WINDOW", "POST_PIXEL"
        )


def mark_stopped() -> None:
    """Tell the current modal it must stop (without touching the draw)."""
    global _running
    _running = False
    reset_hover_cache()  # file load: areas are recreated


def stop() -> None:
    """Remove the draw handler (FIRST, INV-UI-4) then signal the modal to stop."""
    global _draw_handle, _running
    if _draw_handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle, "WINDOW")
        _draw_handle = None
    _running = False
    _input_history.clear()


# --- Formatting an input ---------------------------------------------------


def _format_event(event: bpy.types.Event) -> str:
    """Format an event as a label, e.g. 'Ctrl+Z', 'Shift+A', 'Tab', 'LEFTMOUSE'."""
    if event.type == "OSKEY":
        return os_key_label()
    if event.type in _MODIFIER_LABELS:
        return _MODIFIER_LABELS[event.type]
    parts: list[str] = []
    if event.ctrl:
        parts.append("Ctrl")
    if event.shift:
        parts.append("Shift")
    if event.alt:
        parts.append("Alt")
    if event.oskey:
        parts.append(os_key_label())
    parts.append(_KEY_LABELS.get(event.type, event.type))
    return "+".join(parts)


def _tag_redraw_view3d() -> None:
    """Force a redraw of all VIEW_3D areas."""
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


# Window + rectangle (x0, y0, x1, y1) of the last hovered area: as long as the
# mouse stays inside, no walk over the areas (by far the most frequent MOUSEMOVE case).
# [screen, x0, y0, x1, y1]: the screen changes with the workspace (Layout -> Animation).
_hover_rect: list[int] = [0, 0, 0, -1, -1]
_MOVE_EVENTS = frozenset({"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"})


def _track_hovered_area(context: bpy.types.Context, event_type: str, x: int, y: int) -> None:
    """Record the view under the mouse in core.pointer (the bridge subscribes to it).

    Blender sends shortcuts to the hovered area: it is what tells which
    view we are working in. Areas outside the catalog (top bar, status bar) are
    ignored: crossing them must not change what the clients show.
    Any event other than a move (end-of-resize click, editor or workspace
    change…) invalidates the cache: the area may have changed under the mouse.
    """
    window = getattr(context, "window", None)
    screen = getattr(window, "screen", None) if window is not None else None
    if screen is None:
        return
    window_ptr = window.as_pointer()
    screen_ptr = screen.as_pointer()
    ptr, x0, y0, x1, y1 = _hover_rect
    if event_type in _MOVE_EVENTS and ptr == screen_ptr and x0 <= x < x1 and y0 <= y < y1:
        return
    for area in screen.areas:
        if area.x <= x < area.x + area.width and area.y <= y < area.y + area.height:
            _hover_rect[:] = [screen_ptr, area.x, area.y, area.x + area.width, area.y + area.height]
            ui_type = area.ui_type
            if ui_type in EDITOR_BY_UI_TYPE:
                pointer.set_hovered(
                    pointer.HoveredArea(
                        ui_type=ui_type,
                        area_type=area.type,
                        window_ptr=window_ptr,
                        area_ptr=area.as_pointer(),
                        x=x,
                        y=y,
                    )
                )
            return


def reset_hover_cache() -> None:
    """Forget the cached area (areas are recreated when a file loads)."""
    _hover_rect[:] = [0, 0, 0, -1, -1]
    pointer.reset()


def _process_event(event: bpy.types.Event, context: bpy.types.Context) -> None:
    """Handle a modal event: remember the mouse, stack valid PRESS events.

    Resolving the binding (keymap_resolver) happens HERE, on the main
    thread at event time (INV-UI-6), never in the draw callback.

    Wrapped outside modal(): an exception escaping modal() makes
    Blender remove the handler (the modal “stops listening”). Here we swallow
    everything, and modal() ALWAYS returns PASS_THROUGH to stay alive.
    """
    try:
        _mouse[0], _mouse[1] = event.mouse_x, event.mouse_y
        _track_hovered_area(context, event.type, event.mouse_x, event.mouse_y)
        if event.type not in _IGNORED_TYPES and event.value == "PRESS":
            binding = keymap_resolver.resolve(
                event.type, event.ctrl, event.shift, event.alt, context
            )
            _input_history.append(InputEntry(label=_format_event(event), binding=binding))
            _tag_redraw_view3d()
    except Exception:  # noqa: BLE001
        log.exception("error while handling a capture event")


# --- “Remote command” input (bridge) ---------------------------------------


def _describe_command(
    op: str, params: dict, result: dict
) -> tuple[str | None, dict | None, str]:
    """Map (op, params, result) -> (idname for shortcut, props, description).

    PURE. idname None = no relevant shortcut (brush, property, selection).
    """
    # The params come from the network: a refused command may carry any JSON type.
    if op == "operator.run":
        idname = params.get("idname")
        args = params.get("args")
        return (
            idname if isinstance(idname, str) else None,
            args if isinstance(args, dict) and args else None,
            str(idname or "operator.run"),
        )
    if op == "mode.set":
        mode = params.get("mode")
        props = {"mode": mode} if isinstance(mode, str) and mode else None
        return "object.mode_set", props, f"mode ▸ {mode}"
    if op == "brush.activate":
        res = result.get("result")
        name = (res.get("active_brush") if isinstance(res, dict) else None) or (
            str(params.get("relative_asset_identifier") or "").replace("\\", "/").rsplit("/", 1)[-1]
        )
        return None, None, f"brush ▸ {name}"
    if op == "property.set":
        return None, None, f"{params.get('path')} = {params.get('value')}"
    if op == "object.set_active":
        return None, None, f"object ▸ {params.get('name')}"
    if op == "script.run":
        name = str(params.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
        return None, None, f"script ▸ {name}"
    return None, None, op


def push_command_result(op: str, params: dict, result: dict) -> None:
    """Add to the overlay what the bridge just ran + the Blender shortcut.

    Called AFTER execution, on the main thread (engine tick).
    THREAD: main. Never raises.
    """
    try:
        ok = result.get("status") == "ok"
        idname, props, desc = _describe_command(op, params, result)
        shortcut = None
        if idname:
            shortcut = keymap_resolver.resolve_shortcut(idname, bpy.context, props)
        if not ok:
            desc = f"✗ {desc}"
        _input_history.append(
            InputEntry(
                label=shortcut or _NO_BINDING,
                binding=desc,
                source="bridge" if ok else "bridgeerr",
            )
        )
        _tag_redraw_view3d()
    except Exception:  # noqa: BLE001 - UI feedback must never break the bridge
        log.exception("push_command_result error")


# --- Operators -------------------------------------------------------------


class BCB_OT_input_capture(bpy.types.Operator):
    bl_idname = "bcb.input_capture"
    bl_label = "BlueBerry Input Capture"

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        """Start the capture modal. THREAD: main.

        The draw handler is NOT managed here (it is installed at register, decoupled).
        A new invocation takes an “epoch”: any older modal
        still alive will cancel itself on the next event.
        """
        global _running, _epoch
        _epoch += 1
        self._epoch = _epoch
        _running = True
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        """Capture events. ALWAYS returns PASS_THROUGH (INV-UI-1).

        Stops (CANCELLED) if a stop was requested (`_running` False) or if a
        newer invocation took over (stale epoch).
        """
        if not _running or self._epoch != _epoch:
            return {"CANCELLED"}
        _process_event(event, context)
        return {"PASS_THROUGH"}

    def cancel(self, _context: bpy.types.Context) -> None:
        """Called when Blender ends the modal (e.g. loading a .blend).

        Updates the state so that a clean restart is possible.
        """
        global _running
        if getattr(self, "_epoch", None) == _epoch:
            _running = False


class BCB_OT_toggle_overlay(bpy.types.Operator):
    bl_idname = "bcb.toggle_overlay"
    bl_label = "BlueBerry: Toggle Overlay"
    bl_description = "Show or hide the input overlay"

    def execute(self, _context: bpy.types.Context) -> set[str]:
        set_enabled(not _enabled)
        return {"FINISHED"}


# --- Drawing (POST_PIXEL) ---------------------------------------------------


def _draw_callback() -> None:
    """Draw the overlay in the active viewport (under the mouse).

    Does not access a fixed “global” bpy.context: during a draw handler,
    bpy.context.area/region designate the region being drawn (INV-UI-2).
    Only draws in the viewport under the mouse (INV-UI-6).
    """
    try:
        if not _enabled or not _input_history:
            return
        area = bpy.context.area
        region = bpy.context.region
        if area is None or region is None or area.type != "VIEW_3D":
            return
        if region.type != "WINDOW":
            return
        mx, my = _mouse
        if not (
            area.x <= mx <= area.x + area.width
            and area.y <= my <= area.y + area.height
        ):
            return
        _render(region)
    except Exception:  # noqa: BLE001 - a draw must never spam/break
        log.exception("error in the overlay draw callback")


def _render(region: bpy.types.Region) -> None:
    entries = list(_input_history)
    n = len(entries)
    x0 = region.width - PANEL_WIDTH - MARGIN
    x1 = region.width - MARGIN
    y0 = MARGIN
    y1 = MARGIN + n * LINE_HEIGHT + _PADDING * 2

    # Semi-transparent background. TRI_FAN was removed from Blender's modern GPUs
    # (GL/Metal/Vulkan) -> we draw a quad as indexed TRIS.
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    batch = batch_for_shader(
        shader,
        "TRIS",
        {"pos": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]},
        indices=[(0, 1, 2), (0, 2, 3)],
    )
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_float("color", (0.0, 0.0, 0.0, BG_ALPHA))
    batch.draw(shader)
    gpu.state.blend_set("NONE")

    # Text lines: newest at the bottom. Label on the left, binding on the right
    # (dimmed color). Missing binding -> "—".
    font_id = 0
    blf.size(font_id, FONT_SIZE)
    label_x = x0 + _PADDING
    binding_x = x0 + _BINDING_COLUMN
    for i, entry in enumerate(reversed(entries)):
        text_y = y0 + _PADDING + i * LINE_HEIGHT
        # Label color by origin: key (white), bridge command (green),
        # failed bridge command (red) -> network commands stand out at a glance.
        if entry.source == "bridge":
            label_rgb = (0.43, 0.91, 0.66)
        elif entry.source == "bridgeerr":
            label_rgb = (1.0, 0.54, 0.54)
        else:
            label_rgb = (0.95, 0.95, 0.95)
        blf.color(font_id, *label_rgb, 1.0)
        blf.position(font_id, label_x, text_y, 0.0)
        blf.draw(font_id, entry.label)
        blf.color(font_id, 0.70, 0.70, 0.70, 1.0)
        blf.position(font_id, binding_x, text_y, 0.0)
        blf.draw(font_id, entry.binding or _NO_BINDING)
