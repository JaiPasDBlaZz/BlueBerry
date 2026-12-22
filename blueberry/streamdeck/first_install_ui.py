# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""First installation assistant, shown in the Preferences window.

A dialog of Blender closes as soon as a click misses it, and cannot show the progress of the
installation. The assistant is therefore drawn in place of the preferences of the add-on, in the
Preferences window: it stays open, shows the installation while it runs, and closes by itself
once everything is done.

Order of the steps. OpenDeck: Hello, Stream Decks, pages of each one, installation. Stream Deck
app: its decks are only told by the plugin, so on a first installation the order is Hello,
installation, then Stream Decks and pages once the plugin talks to Blender.
"""

from __future__ import annotations

import time

import bpy

from ..core.logging import get_logger
from . import deck_pages as dp
from . import deck_pages_ui as dpu
from . import logo
from .deck_add import plugin_transport
from .installer import plan as p
from .installer import ui as iui
from .profiles import ProfileError

log = get_logger(__name__)

_ADDON = __package__.rsplit(".", 1)[0]
HELLO, DECKS, INSTALL = "HELLO", "DECKS", "INSTALL"
_CONNECT_WAIT = 600.0
_ALL = (dp.MODE, dp.EDITOR, dp.CUSTOM)
_KINDS = {"ALL": _ALL, "MODES": (dp.MODE,), "NONE": ()}


class _Run:
    """What is not worth a property: the window opened for the assistant, the waiting."""

    window: int | None = None  # pointer of the Preferences window opened by the assistant
    waiting_since: float = 0.0
    message: str = ""  # last error, shown above the buttons


class BCB_PG_wizard(bpy.types.PropertyGroup):
    active: bpy.props.BoolProperty(default=False)  # type: ignore[valid-type]
    step: bpy.props.StringProperty(default=HELLO)  # type: ignore[valid-type]
    # Stream Deck app, plugin not installed yet: the decks are chosen after the installation.
    late: bpy.props.BoolProperty(default=False)  # type: ignore[valid-type]
    installed: bpy.props.BoolProperty(default=False)  # type: ignore[valid-type]
    decks: bpy.props.CollectionProperty(type=dpu.BCB_PG_setup_deck)  # type: ignore[valid-type]
    pages: bpy.props.CollectionProperty(type=dpu.BCB_PG_setup_page)  # type: ignore[valid-type]


def state(context: bpy.types.Context | None = None) -> BCB_PG_wizard | None:
    wm = (context or bpy.context).window_manager
    return getattr(wm, "bcb_wizard", None)


def is_active(context: bpy.types.Context) -> bool:
    w = state(context)
    return bool(w is not None and w.active)


def steps(w: BCB_PG_wizard) -> list[str]:
    chosen = [DECKS, *(f"D{i}" for i, deck in enumerate(w.decks) if deck.use)]
    return [HELLO, INSTALL, *chosen] if w.late else [HELLO, *chosen, INSTALL]


def step_label(w: BCB_PG_wizard, step: str) -> str:
    if step == HELLO:
        return "Hello"
    if step == DECKS:
        return "Stream Decks"
    if step == INSTALL:
        return "Install"
    return str(w.decks[int(step[1:])].label)


def _fill(w: BCB_PG_wizard, decks: list[dp.Deck]) -> None:
    w.decks.clear()
    w.pages.clear()
    for index, deck in enumerate(decks):
        item = w.decks.add()
        item.device, item.label, item.use = deck.id, deck.label, deck.on
        for page in deck.pages:
            row = w.pages.add()
            row.deck, row.number, row.kind = index, page.number, page.kind
            row.label = f"{page.number} {page.name}"
            row.use = page.wanted


def _read(context: bpy.types.Context) -> list[dp.Deck]:
    try:
        return dpu.read(context)
    except ProfileError:
        return []


def _redraw() -> None:
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "PREFERENCES":
                area.tag_redraw()


def start(context: bpy.types.Context) -> bool:
    """Prepare the assistant and show it. False: it could not be shown here."""
    w = state(context)
    if w is None:
        return False
    dpu.mark_first_run()
    host = iui.environment(refresh=True).host
    decks = _read(context)
    _fill(w, decks)
    w.late = not host.is_opendeck and not decks
    w.installed, w.step, w.active = False, HELLO, True
    _Run.message = ""
    return True


def open_window() -> bool:
    """Open the Preferences window on the add-on, from a timer. The assistant is drawn there."""
    wm = bpy.context.window_manager
    if not wm.windows:
        return False
    before = {window.as_pointer() for window in wm.windows}
    try:
        with bpy.context.temp_override(window=wm.windows[0]):
            if not start(bpy.context):
                return False
            bpy.ops.preferences.addon_show(module=_ADDON)
    except (RuntimeError, AttributeError, TypeError) as exc:
        log.info("first installation assistant not opened: %s", exc)
        stop()
        return False
    new = [window.as_pointer() for window in wm.windows if window.as_pointer() not in before]
    _Run.window = new[0] if new else None
    return True


def stop() -> None:
    w = state()
    if w is not None:
        w.active = False
    if bpy.app.timers.is_registered(_connected_timer):
        bpy.app.timers.unregister(_connected_timer)
    _redraw()


def _close_window() -> None:
    """Close the window the assistant opened, never one the user opened."""
    pointer, _Run.window = _Run.window, None
    stop()
    if pointer is None:
        return None
    wm = bpy.context.window_manager
    for window in wm.windows:
        if window.as_pointer() == pointer and len(wm.windows) > 1:
            try:
                with bpy.context.temp_override(window=window):
                    bpy.ops.wm.window_close()
            except RuntimeError as exc:
                log.info("assistant window not closed: %s", exc)
    return None


def _finish() -> None:
    # Not from inside the operator that runs in this window: a moment later.
    bpy.app.timers.register(_close_window, first_interval=0.6)


def _connected_timer() -> float | None:
    w = state()
    if w is None or not w.active:
        return None
    if time.monotonic() - _Run.waiting_since > _CONNECT_WAIT:
        _Run.message = (
            "The plugin did not answer. Open the Stream Deck app, then use “Choose decks and "
            "pages” in these preferences."
        )
        _redraw()
        return None
    transport = plugin_transport()
    if transport is None or not transport.is_active or not transport.plugin_connected:
        return 2.0
    decks = _read(bpy.context)
    if not decks:
        return 2.0  # connected, its Stream Decks not told yet
    _fill(w, decks)
    _redraw()
    return None


def _installed() -> None:
    """The installation ended well (called on the main thread)."""
    w = state()
    if w is None or not w.active:
        return
    w.installed = True
    if not w.late:
        _finish()
        return
    w.step = DECKS
    _Run.waiting_since = time.monotonic()
    if not bpy.app.timers.is_registered(_connected_timer):
        bpy.app.timers.register(_connected_timer, first_interval=1.0)
    _redraw()


def _choice(w: BCB_PG_wizard) -> dp.Choice | str:
    """The choice made in the steps, or the line that says what is wrong with it."""
    return dpu.choice_of_rows(w.decks, w.pages)


# --------------------------------------------------------------------------- operators


class BCB_OT_wizard_open(bpy.types.Operator):
    bl_idname = "bcb.wizard_open"
    bl_label = "Open the first installation assistant"
    bl_description = (
        "Show again the assistant of the first installation: the Stream Decks, the pages of "
        "each one, then the installation"
    )

    def execute(self, context: bpy.types.Context) -> set[str]:
        if not start(context):
            self.report({"ERROR"}, "The assistant is not available")
            return {"CANCELLED"}
        _Run.window = None  # shown in the window the user is in: it is theirs
        return {"FINISHED"}


class BCB_OT_wizard_close(bpy.types.Operator):
    bl_idname = "bcb.wizard_close"
    bl_label = "Close the assistant"
    bl_description = (
        "Leave the assistant. Everything it does is also in the preferences of the add-on"
    )

    def execute(self, _context: bpy.types.Context) -> set[str]:
        if state() is not None and state().installed and _Run.window is not None:
            _finish()
        else:
            _Run.window = None
            stop()
        return {"FINISHED"}


class BCB_OT_wizard_move(bpy.types.Operator):
    bl_idname = "bcb.wizard_move"
    bl_label = "Next"
    bl_description = "Go to another step of the assistant"
    bl_options = {"INTERNAL"}

    by: bpy.props.IntProperty(default=1)  # type: ignore[valid-type]

    def execute(self, context: bpy.types.Context) -> set[str]:
        w = state(context)
        if w is None:
            return {"CANCELLED"}
        names = steps(w)
        index = names.index(w.step) if w.step in names else 0
        w.step = names[max(0, min(len(names) - 1, index + self.by))]
        _Run.message = ""
        return {"FINISHED"}


class BCB_OT_wizard_pick(bpy.types.Operator):
    bl_idname = "bcb.wizard_pick"
    bl_label = "Pick pages"
    bl_description = "Check these pages for this Stream Deck, uncheck the others"
    bl_options = {"INTERNAL"}

    kinds: bpy.props.StringProperty(default="ALL")  # type: ignore[valid-type]

    def execute(self, context: bpy.types.Context) -> set[str]:
        w = state(context)
        if w is None:
            return {"CANCELLED"}
        kinds = _KINDS.get(self.kinds, _ALL)
        for page in w.pages:
            if w.step == f"D{page.deck}":
                page.use = page.kind in kinds
        return {"FINISHED"}


class BCB_OT_wizard_install(bpy.types.Operator):
    bl_idname = "bcb.wizard_install"
    bl_label = "Install"
    bl_description = "Install the Stream Deck plugin and the chosen Blender pages"

    @classmethod
    def poll(cls, _context: bpy.types.Context) -> bool:
        return not iui.running()

    def execute(self, context: bpy.types.Context) -> set[str]:
        w = state(context)
        if w is None:
            return {"CANCELLED"}
        _Run.message = ""
        if not w.late and len(w.decks):
            error = _save(context, w)
            if error:
                _Run.message = error
                return {"CANCELLED"}
        plan = p.make_plan(iui.environment(refresh=True), iui.options(context))
        if plan.blockers:
            _Run.message = plan.blockers[0]
            return {"CANCELLED"}
        if not plan.runnable:
            _installed()
            return {"FINISHED"}
        iui.after_install(_installed)
        # Run from the main window: the installation goes on if this one is closed.
        window = context.window_manager.windows[0]
        with context.temp_override(window=window):
            bpy.ops.bcb.full_install("INVOKE_DEFAULT", confirmed=True)
        return {"FINISHED"}


class BCB_OT_wizard_apply(bpy.types.Operator):
    bl_idname = "bcb.wizard_apply"
    bl_label = "Finish"
    bl_description = "Save the choice of Stream Decks and pages, and close the assistant"

    def execute(self, context: bpy.types.Context) -> set[str]:
        w = state(context)
        if w is None:
            return {"CANCELLED"}
        error = _save(context, w)
        if error:
            _Run.message = error
            return {"CANCELLED"}
        _finish()
        return {"FINISHED"}


def _save(context: bpy.types.Context, w: BCB_PG_wizard) -> str | None:
    choice = _choice(w)
    if isinstance(choice, str):
        return choice
    try:
        dpu.apply_choice(context, choice)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        log.exception("choice of pages failed")
        return f"Choice not saved: {exc}"
    return None


# --------------------------------------------------------------------------- drawing


def draw(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    w = state(context)
    if w is None:
        return
    names = steps(w)
    w_step = w.step if w.step in names else names[0]
    box = layout.box()
    header = box.row()
    header.label(text="BananaDeck: first installation", icon_value=logo.icon())
    header.operator(BCB_OT_wizard_close.bl_idname, text="", icon="X", emboss=False)
    trail = box.row(align=True)
    for name in names:
        cell = trail.row(align=True)
        cell.active = name == w_step
        cell.label(text=step_label(w, name), icon="LAYER_ACTIVE" if name == w_step else "DOT")
    box.separator()
    body = box.column()
    if w_step == HELLO:
        _draw_hello(body, w)
    elif w_step == DECKS:
        _draw_decks(body, w)
    elif w_step == INSTALL:
        _draw_install(body, context, w)
    else:
        _draw_pages(body, w, int(w_step[1:]))
    if _Run.message:
        dpu.lines(box, _Run.message, "ERROR")
    box.separator()
    _draw_buttons(box.row(), w, names, w_step)


def _draw_buttons(row: bpy.types.UILayout, w: BCB_PG_wizard, names: list[str], step: str) -> None:
    row.scale_y = 1.4
    busy = iui.running()
    index = names.index(step)
    back = row.row()
    # After the installation there is no way back to it.
    back.enabled = index > 0 and not busy and not (w.installed and names[index - 1] == INSTALL)
    back.operator(BCB_OT_wizard_move.bl_idname, text="Back", icon="BACK").by = -1
    forward = row.row()
    last = index == len(names) - 1
    if step == INSTALL and not w.installed:
        forward.enabled = not busy
        forward.operator(BCB_OT_wizard_install.bl_idname, icon="IMPORT")
    elif last and w.late:
        forward.enabled = len(w.decks) > 0
        forward.operator(BCB_OT_wizard_apply.bl_idname, icon="CHECKMARK")
    elif last:
        forward.operator(BCB_OT_wizard_close.bl_idname, text="Close", icon="CHECKMARK")
    else:
        forward.enabled = not (w.late and step == DECKS and not len(w.decks))
        forward.operator(BCB_OT_wizard_move.bl_idname, text="Next", icon="FORWARD").by = 1


def _draw_hello(layout: bpy.types.UILayout, w: BCB_PG_wizard) -> None:
    env = iui.environment()
    layout.label(
        text="Hello! BananaDeck puts Blender on your Stream Deck.", icon_value=logo.icon()
    )
    texts = [
        "This assistant installs the Stream Deck plugin and the Blender pages: one page per "
        "mode and per editor, shown by themselves while you work.",
    ]
    if w.late:
        texts.append(
            "The plugin is installed first: the Stream Deck app tells which Stream Decks are "
            "plugged in through it. You then choose the Stream Decks and the pages of each one."
        )
    else:
        texts.append(
            "You choose the Stream Decks, then the pages of each one, and the last step installs "
            "everything. Nothing is installed before you press “Install”."
        )
    texts.append("Everything can be changed later in the preferences of the add-on.")
    for text in texts:
        dpu.lines(layout, text, "DOT")
    row = layout.box().row()
    row.label(text=env.platform.label, icon="DESKTOP")
    row.label(
        text=f"{env.host.name} " + ("found" if env.host.installed else "missing"),
        icon="CHECKMARK" if env.host.installed else "ERROR",
    )
    if not env.host.installed:
        dpu.lines(layout, f"Install {env.host.name} first, then come back here.", "ERROR")
        layout.operator(
            "wm.url_open", text=f"Install {env.host.name}", icon="URL"
        ).url = env.host.install_url
        layout.operator(iui.BCB_OT_refresh_install.bl_idname, icon="FILE_REFRESH")


def _draw_decks(layout: bpy.types.UILayout, w: BCB_PG_wizard) -> None:
    if not len(w.decks):
        if w.late:
            text = (
                "Waiting for the plugin: open the Stream Deck app and accept the plugin and its "
                "profile if it asks. Your Stream Decks are listed here as soon as it answers."
            )
            dpu.lines(layout, text, "SORTTIME")
        else:
            dpu.lines(
                layout,
                "No Stream Deck is known yet. Once one is plugged in, choose its pages with "
                "“Choose decks and pages” in the preferences of the add-on.",
                "INFO",
            )
        return
    layout.label(text="Stream Decks that get the Blender pages:")
    column = layout.box().column(align=True)
    for deck in w.decks:
        column.prop(deck, "use", text=deck.label)
    layout.label(text="An unchecked Stream Deck is left alone", icon="INFO")


def _draw_pages(layout: bpy.types.UILayout, w: BCB_PG_wizard, index: int) -> None:
    row = layout.row(align=True)
    row.label(text=f"Pages of {w.decks[index].label}:")
    for text, kinds in (("All", "ALL"), ("Modes only", "MODES"), ("None", "NONE")):
        row.operator(BCB_OT_wizard_pick.bl_idname, text=text).kinds = kinds
    mine = [page for page in w.pages if page.deck == index]
    for kind, title in (
        (dp.MODE, "Modes"),
        (dp.EDITOR, "Editors, shown when the mouse is over them"),
        (dp.CUSTOM, "Your pages"),
    ):
        rows = [page for page in mine if page.kind == kind]
        if not rows:
            continue
        layout.label(text=title)
        grid = layout.box().grid_flow(row_major=True, columns=3, align=True)
        for page in rows:
            grid.prop(page, "use", text=page.label)
    dpu.lines(
        layout,
        "In a mode or an editor whose page is left out, the Stream Deck keeps the page it shows.",
        "INFO",
    )


def _draw_install(
    layout: bpy.types.UILayout, context: bpy.types.Context, w: BCB_PG_wizard
) -> None:
    if iui.running():
        iui.draw_progress(layout)
        return
    if w.installed:
        layout.label(text="Installation finished", icon="CHECKMARK")
        iui.draw_last_run(layout)
        return
    iui.draw_last_run(layout)  # a failed try stays visible
    plan = p.make_plan(iui.environment(), iui.options(context))
    if not plan.blockers and not plan.runnable:
        layout.label(text="Everything is already installed", icon="CHECKMARK")
    else:
        layout.label(text="“Install” does this on this computer:")
    for step in plan.steps:
        if step.done:
            continue
        sub = layout.box()
        sub.label(text=step.title, icon="LAYER_ACTIVE")
        for detail in step.details:
            dpu.lines(sub, detail, "BLANK1")
    for note in plan.notes:
        dpu.lines(layout, note, "INFO")
    for blocker in plan.blockers:
        dpu.lines(layout, blocker, "ERROR")
    if not w.late:
        dpu.lines(layout, "This window closes by itself once the installation is finished.", "INFO")


def register() -> None:
    bpy.types.WindowManager.bcb_wizard = bpy.props.PointerProperty(type=BCB_PG_wizard)


def unregister() -> None:
    if bpy.app.timers.is_registered(_connected_timer):
        bpy.app.timers.unregister(_connected_timer)
    if hasattr(bpy.types.WindowManager, "bcb_wizard"):
        del bpy.types.WindowManager.bcb_wizard


CLASSES = (
    BCB_PG_wizard,
    BCB_OT_wizard_open,
    BCB_OT_wizard_close,
    BCB_OT_wizard_move,
    BCB_OT_wizard_pick,
    BCB_OT_wizard_install,
    BCB_OT_wizard_apply,
)
