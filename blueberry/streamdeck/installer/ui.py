# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""“Install everything” button of the preferences: plan shown, confirmation, background run.

The logic is in plan.py and run.py (no bpy). Here: the display, the confirmation box that
lists in plain words what will be downloaded, run and copied, and a modal operator that follows
the worker thread without freezing Blender (a Rust build takes several minutes).
"""

from __future__ import annotations

import collections
import json
import tempfile
import textwrap
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import bpy

from ...core.logging import get_logger
from .. import logo, opendeck
from . import plan as p
from . import run as r

log = get_logger(__name__)

_ADDON = __package__.rsplit(".", 2)[0]  # root package of the addon (preferences)
_ENV_TTL = 10.0  # the panel redraws often: detection is only redone every 10 s
_WRAP = 80


# --------------------------------------------------------------------------- state


@dataclass
class _RunState:
    running: bool = False
    step: str = ""
    lines: collections.deque[str] = field(default_factory=lambda: collections.deque(maxlen=200))
    results: list[str] = field(default_factory=list)
    error: str | None = None
    cancelled: bool = False
    finished_at: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def log(self, line: str) -> None:
        with self.lock:
            self.lines.append(line)
        log.info("installation: %s", line)


_state = _RunState()
# Called once, on the main thread, after the next installation that ends without an error.
_after_install: list[Callable[[], None]] = []
_env_cache: tuple[float, p.Environment] | None = None


def environment(refresh: bool = False) -> p.Environment:
    global _env_cache
    now = time.monotonic()
    if refresh or _env_cache is None or now - _env_cache[0] > _ENV_TTL:
        _env_cache = (now, p.detect())
    return _env_cache[1]


def after_install(callback: Callable[[], None]) -> None:
    """Run `callback` once the next installation has finished well."""
    _after_install.append(callback)


def _status(context: bpy.types.Context, text: str | None) -> None:
    """Progress in the status bar: the installation may run with the preferences closed."""
    workspace = getattr(context, "workspace", None)
    if workspace is not None:
        workspace.status_text_set(text)


def _prefs(context: bpy.types.Context) -> bpy.types.AddonPreferences | None:
    addon = context.preferences.addons.get(_ADDON)
    return addon.preferences if addon else None


def _decks_off(prefs: bpy.types.AddonPreferences, host: p.Host) -> tuple[str, ...]:
    """Plugin setting first (its settings panel changes it too), otherwise the choice made here:
    OpenDeck deletes the plugin's settings when it is uninstalled."""
    if host.decks_off is not None:
        return host.decks_off
    return tuple(d for d in prefs.plugin_decks_off.split(",") if d)


def _pages_off(prefs: bpy.types.AddonPreferences, host: p.Host) -> dict[str, tuple[int, ...]]:
    """Like `_decks_off`: the plugin setting first, otherwise the choice kept here."""
    if host.pages_off is not None:
        return dict(host.pages_off)
    try:
        raw = json.loads(prefs.plugin_pages_off) if prefs.plugin_pages_off else {}
    except ValueError:
        return {}
    return {
        str(deck): tuple(n for n in numbers if type(n) is int)
        for deck, numbers in (raw.items() if isinstance(raw, dict) else ())
        if isinstance(numbers, list)
    }


def _options(context: bpy.types.Context) -> p.Options:
    prefs = _prefs(context)
    online = bool(getattr(bpy.app, "online_access", True))
    if prefs is None:
        return p.Options(online=online)
    source = bpy.path.abspath(prefs.plugin_source_dir).strip() if prefs.plugin_source_dir else ""
    return p.Options(
        online=online,
        force_build=prefs.plugin_force_build,
        source_dir=Path(source) if source else None,
        install_profile=prefs.plugin_install_profile,
        decks_off=_decks_off(prefs, environment().host),
        pages_off=_pages_off(prefs, environment().host),
    )


def _workdir() -> Path:
    """Persistent working folder of the extension (sources, cargo target/); otherwise /tmp."""
    try:
        return Path(bpy.utils.extension_path_user(_ADDON, path="installer", create=True))
    except (ValueError, AttributeError, OSError):
        return Path(tempfile.mkdtemp(prefix="bcb-install-"))


def _wrapped(layout: bpy.types.UILayout, text: str, icon: str = "NONE") -> None:
    for i, line in enumerate(textwrap.wrap(text, _WRAP) or [""]):
        layout.label(text=line, icon=icon if i == 0 else "BLANK1")


def _redraw() -> None:
    wm = bpy.context.window_manager
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type in ("PREFERENCES", "VIEW_3D"):
                area.tag_redraw()


# --------------------------------------------------------------------------- operators


class BCB_OT_full_install(bpy.types.Operator):
    bl_idname = "bcb.full_install"
    bl_label = "Install everything"
    bl_description = (
        "Install the native Stream Deck plugin and the “Blender” profile for your system. "
        "The list of what will be done is shown before starting"
    )

    confirmed: bpy.props.BoolProperty(  # type: ignore[valid-type]
        description="The list of what is done was already shown and accepted: start at once",
        default=False,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    _timer = None
    _thread: threading.Thread | None = None

    @classmethod
    def poll(cls, _context: bpy.types.Context) -> bool:
        return not _state.running

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        self._plan = p.make_plan(environment(refresh=True), _options(context))
        if self._plan.blockers:
            self.report({"WARNING"}, self._plan.blockers[0])
            return {"CANCELLED"}
        if not self._plan.runnable:
            self.report({"INFO"}, "Everything is already installed")
            return {"CANCELLED"}
        if self.confirmed:
            return self.execute(context)
        return context.window_manager.invoke_props_dialog(
            self, width=620, title="Stream Deck plugin installation", confirm_text="Install"
        )

    def draw(self, context: bpy.types.Context) -> None:
        plan = getattr(self, "_plan", None) or p.make_plan(environment(), _options(context))
        layout = self.layout
        layout.label(text="Here is what will be done on this computer:")
        for step in plan.steps:
            if step.done:
                continue
            box = layout.box()
            box.label(text=step.title, icon="LAYER_ACTIVE")
            for detail in step.details:
                _wrapped(box, detail, "BLANK1")
        for note in plan.notes:
            _wrapped(layout, note, "INFO")

    def execute(self, context: bpy.types.Context) -> set[str]:
        plan = getattr(self, "_plan", None) or p.make_plan(
            environment(refresh=True), _options(context)
        )
        if not plan.runnable:
            return {"CANCELLED"}
        global _state
        _state = _RunState(running=True)
        ctx = r.RunContext(
            environment=environment(),
            options=_options(context),
            plan=plan,
            workdir=_workdir(),
            log=_state.log,
            cancel=_state.cancel,
        )
        self._thread = threading.Thread(target=_worker, args=(ctx, _state), daemon=True)
        self._thread.start()
        wm = context.window_manager
        self._timer = wm.event_timer_add(0.25, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        _redraw()
        if self._thread is not None and self._thread.is_alive():
            _status(context, f"BananaDeck installation: {_state.step}…")
            return {"PASS_THROUGH"}
        context.window_manager.event_timer_remove(self._timer)
        _status(context, None)
        environment(refresh=True)
        callbacks = list(_after_install)
        _after_install.clear()
        if _state.error:
            self.report({"ERROR"}, f"Installation interrupted: {_state.error}")
        elif _state.cancelled:
            self.report({"WARNING"}, "Installation cancelled")
        else:
            self.report({"INFO"}, "; ".join(_state.results) or "Installation finished")
            for callback in callbacks:
                callback()
        return {"FINISHED"}


def _worker(ctx: r.RunContext, state: _RunState) -> None:
    try:
        r.prepare(ctx)
        for step in ctx.plan.steps:
            if step.done:
                continue
            state.step = step.title
            state.log(f"— {step.title}")
            r.run_step(step, ctx)
        state.results = list(ctx.result)
    except r.Cancelled:
        state.cancelled = True
        state.results = list(ctx.result)  # what was finished before, e.g. Rust
    except Exception as exc:  # noqa: BLE001 - every failure is shown to the user
        log.exception("installation: failed")
        state.error = str(exc) or type(exc).__name__
        state.log(f"Error: {state.error}")
    finally:
        state.running = False
        state.finished_at = time.monotonic()


class BCB_OT_cancel_install(bpy.types.Operator):
    bl_idname = "bcb.cancel_install"
    bl_label = "Cancel"
    bl_description = "Stop the running installation. Nothing is left half installed"

    def execute(self, _context: bpy.types.Context) -> set[str]:
        _state.cancel.set()
        return {"FINISHED"}


class BCB_OT_refresh_install(bpy.types.Operator):
    bl_idname = "bcb.refresh_install"
    bl_label = "Refresh"
    bl_description = (
        "Re-read what is installed (after installing OpenDeck, plugging in a device…)"
    )

    def execute(self, _context: bpy.types.Context) -> set[str]:
        environment(refresh=True)
        return {"FINISHED"}


class BCB_OT_toggle_deck(bpy.types.Operator):
    bl_idname = "bcb.toggle_deck"
    bl_label = "Blender pages on this Stream Deck"
    bl_description = (
        "Checked: the Blender pages are added to this Stream Deck and follow the mode. "
        "Unchecked: it is left alone, its current pages are kept"
    )

    device: bpy.props.StringProperty()  # type: ignore[valid-type]

    def execute(self, context: bpy.types.Context) -> set[str]:
        prefs = _prefs(context)
        host = environment(refresh=True).host
        if prefs is None or host.plugins_dir is None:
            return {"CANCELLED"}
        off = _decks_off(prefs, host)
        if self.device in off:
            off = tuple(d for d in off if d != self.device)
        else:
            off = (*off, self.device)
        prefs.plugin_decks_off = ",".join(off)
        if host.installed_version or host.decks_off is not None:
            try:
                opendeck.write_decks_off(host.plugins_dir.parent, p.PLUGIN_DIR, off)
            except OSError as exc:
                self.report({"ERROR"}, f"Choice not saved: {exc}")
                return {"CANCELLED"}
        environment(refresh=True)
        return {"FINISHED"}


class BCB_OT_copy_text(bpy.types.Operator):
    bl_idname = "bcb.copy_text"
    bl_label = "Copy"
    bl_description = "Copy the command to the clipboard, to paste into a terminal"

    text: bpy.props.StringProperty()  # type: ignore[valid-type]

    def execute(self, context: bpy.types.Context) -> set[str]:
        context.window_manager.clipboard = self.text
        self.report({"INFO"}, "Copied")
        return {"FINISHED"}


# --------------------------------------------------------------------------- panel


def draw_installer(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    env = environment()
    box = layout.box()
    header = box.row()
    header.label(text="BananaDeck: full installation", icon_value=logo.icon())
    header.operator(BCB_OT_refresh_install.bl_idname, text="", icon="FILE_REFRESH")

    host = env.host
    row = box.row()
    row.label(text=env.platform.label, icon="DESKTOP")
    row.label(
        text=f"{host.name} " + ("installed" if host.installed else "missing"),
        icon="CHECKMARK" if host.installed else "ERROR",
    )
    row.label(
        text=f"Plugin v{host.installed_version}" if host.installed_version else "Plugin missing",
        icon="CHECKMARK" if host.installed_version else "X",
    )

    if _state.running:
        _draw_progress(box)
        return
    _draw_last_run(box)

    options = _options(context)
    if host.devices:
        decks = box.column(align=True)
        decks.label(text="Blender pages on:")
        for device in host.devices:
            decks.operator(
                BCB_OT_toggle_deck.bl_idname,
                text=p.deck_label(host, device),
                icon="CHECKBOX_DEHLT" if device in options.decks_off else "CHECKBOX_HLT",
                emboss=False,
            ).device = device

    plan = p.make_plan(env, options)
    update = p.plugin_update(env)
    if update is not None:
        alert = box.row()
        alert.alert = True
        alert.label(
            text=f"The add-on brings Stream Deck plugin v{update[1]}, v{update[0]} is "
            "installed: update it below",
            icon="ERROR",
        )
    col = box.column(align=True)
    for step in plan.steps:
        col.label(text=step.title, icon="CHECKMARK" if step.done else "LAYER_ACTIVE")
    for note in plan.notes:
        _wrapped(box, note, "INFO")
    for blocker in plan.blockers:
        _wrapped(box, blocker, "ERROR")
    if not host.installed:
        box.operator(
            "wm.url_open", text=f"Install {host.name}", icon="URL"
        ).url = host.install_url
    for prereq in env.prerequisites:
        if not prereq.ok and plan.source == p.SOURCE_BUILD:
            row = box.row()
            row.label(text=prereq.fix, icon="CONSOLE")
            if prereq.fix.startswith("http"):
                row.operator("wm.url_open", text="", icon="URL").url = prereq.fix
            else:
                row.operator(BCB_OT_copy_text.bl_idname, text="", icon="COPYDOWN").text = prereq.fix

    action = box.row()
    action.scale_y = 1.4
    action.enabled = plan.runnable
    text = "Install everything" if plan.runnable else "Nothing to install"
    if plan.runnable and update is not None:
        text = f"Update the Stream Deck plugin to v{update[1]}"
    if plan.runnable and host.is_opendeck and host.devices and options.install_profile:
        # The decks and their pages are chosen first, then the list of what is done is shown.
        action.operator("bcb.setup_pages", text=text, icon="IMPORT").install_after = True
    else:
        action.operator(BCB_OT_full_install.bl_idname, text=text, icon="IMPORT")

    prefs = _prefs(context)
    if prefs is not None:
        adv = box.column(heading="Advanced")
        adv.prop(prefs, "plugin_install_profile")
        adv.prop(prefs, "plugin_force_build")
        sub = adv.column()
        sub.active = prefs.plugin_force_build or plan.source == p.SOURCE_BUILD
        sub.prop(prefs, "plugin_source_dir")
        if not getattr(bpy.app, "online_access", True):
            _wrapped(adv, "Online access disabled in Blender: no download", "INFO")
        adv.operator("bcb.wizard_open")


def _draw_progress(box: bpy.types.UILayout) -> None:
    box.label(text=f"In progress: {_state.step}", icon="SORTTIME")
    with _state.lock:
        lines = list(_state.lines)[-8:]
    col = box.column(align=True)
    col.scale_y = 0.8
    for line in lines:
        col.label(text=line[:120])
    if _state.cancel.is_set():
        box.label(text="Cancelling…", icon="CANCEL")
    else:
        box.operator(BCB_OT_cancel_install.bl_idname, icon="CANCEL")


def _draw_last_run(box: bpy.types.UILayout) -> None:
    if _state.finished_at is None:
        return
    if _state.error:
        _wrapped(box, f"Failed: {_state.error}", "ERROR")
        with _state.lock:
            lines = list(_state.lines)[-6:]
        col = box.column(align=True)
        col.scale_y = 0.8
        for line in lines:
            col.label(text=line[:120])
        return
    if _state.cancelled:
        box.label(text="Installation cancelled", icon="INFO")
    for result in _state.results:
        _wrapped(box, result, "CHECKMARK")


def running() -> bool:
    return _state.running


# Shared with the first installation assistant.
options = _options
draw_progress = _draw_progress
draw_last_run = _draw_last_run

CLASSES = (
    BCB_OT_full_install,
    BCB_OT_cancel_install,
    BCB_OT_refresh_install,
    BCB_OT_toggle_deck,
    BCB_OT_copy_text,
)
