# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""ui/ — 3D viewport interface. ENTIRELY self-contained (INV-UI-5).

NEVER imports transport/ or bridge/. register()/unregister() are delegated here.

Note: imports that touch bpy are done *inside* functions, so that
`blueberry.ui.keymap_resolver` (pure) stays importable outside Blender
(tests). Only `core.logging` is imported at the top (bpy-free).
"""

from __future__ import annotations

from ..core.logging import get_logger

log = get_logger(__name__)


def _deferred_start_modal() -> float | None:
    """Start the modal through a deferred timer. THREAD: main.

    The modal MUST be invoked with a valid window context, otherwise
    `modal_handler_add` attaches badly and the modal dies after a single event.
    So we override the context on a real window (and a 3D viewport if
    available). If no window is ready yet, we retry.
    """
    import bpy

    from ..ui import input_overlay

    if input_overlay.is_running():
        return None
    wm = bpy.context.window_manager
    if wm is None or not wm.windows:
        return 0.5  # window not ready yet: retry
    window = wm.windows[0]

    area = region = None
    for candidate in window.screen.areas:
        if candidate.type == "VIEW_3D":
            area = candidate
            region = next((r for r in candidate.regions if r.type == "WINDOW"), None)
            break

    try:
        if area is not None and region is not None:
            with bpy.context.temp_override(window=window, area=area, region=region):
                bpy.ops.bcb.input_capture("INVOKE_DEFAULT")
        else:
            with bpy.context.temp_override(window=window):
                bpy.ops.bcb.input_capture("INVOKE_DEFAULT")
    except Exception:  # noqa: BLE001
        log.exception("failed to start the overlay modal")
    return None  # do not repeat the timer


def _schedule_start() -> None:
    """Schedule (once) the deferred start of the modal. Persistent timer:
    it survives the loading of Blender's startup file.
    """
    import bpy

    if not bpy.app.timers.is_registered(_deferred_start_modal):
        bpy.app.timers.register(_deferred_start_modal, first_interval=0.1, persistent=True)


def _on_load_post(_file: str) -> None:
    """Restart the modal after every .blend load (including at startup).

    Blender CANCELS modal operators when a file loads: without this
    restart, the overlay captures nothing anymore after reopening Blender.
    We force the “stopped” state then schedule a clean deferred start again.
    """
    from ..ui import input_overlay, keymap_resolver

    input_overlay.mark_stopped()
    keymap_resolver.clear_cache()  # the file may carry its own shortcut config
    _schedule_start()


# Equivalent to @persistent, but without importing bpy at module level (import-safe
# outside Blender). No effect if bpy is missing (tests).
try:  # pragma: no cover - depends on the Blender environment
    from bpy.app.handlers import persistent as _persistent

    _on_load_post = _persistent(_on_load_post)
except ModuleNotFoundError:
    pass


def _classes() -> tuple[type, ...]:
    from ..ui import input_overlay, panel

    return (
        input_overlay.BCB_OT_input_capture,
        input_overlay.BCB_OT_toggle_overlay,
        panel.VIEW3D_PT_input_overlay,
    )


def register() -> None:
    """Register the UI classes, install the draw handler, start the modal.

    The draw handler is installed here (decoupled from the modal): it persists across
    file loads, unlike the modal which is restarted via load_post.
    """
    import bpy

    from ..ui import input_overlay

    for cls in _classes():
        bpy.utils.register_class(cls)
    input_overlay.install_draw_handler()
    _schedule_start()
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)


def unregister() -> None:
    """Remove load_post + timer, remove the draw handler, stop the modal, unregister."""
    import bpy

    from ..ui import input_overlay

    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)
    if bpy.app.timers.is_registered(_deferred_start_modal):
        bpy.app.timers.unregister(_deferred_start_modal)
    input_overlay.stop()
    for cls in reversed(_classes()):
        try:
            bpy.utils.unregister_class(cls)
        except (RuntimeError, ValueError):
            pass
