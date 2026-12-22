# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""“Choose decks and pages”: the assistant shown when the Blender pages are installed, and the
list of the pages of each Stream Deck in the preferences. The work is in deck_pages.py, no bpy.

The assistant is one dialog with steps: the Stream Decks, then the pages of each chosen deck,
then a summary. The same dialog changes the choice later; the list under it takes a page away
or changes the modes and editors that show it.

The first time the add-on runs on a computer (not after an update), the same dialog opens by
itself as the first installation assistant: a welcome step first, and the installation as the
last step. See first_run.py for what “first time” means.
"""

from __future__ import annotations

import json
import os
import textwrap
import time
from pathlib import Path
from typing import Any

import bpy

from ..core.logging import get_logger
from . import deck_pages as dp
from . import first_run, logo, opendeck, pages
from .deck_add import plugin_transport
from .installer import plan as p
from .installer.ui import after_install, environment
from .profiles import ProfileError
from .profiles_ui import _count, fail, finish

log = get_logger(__name__)

_ADDON = __package__.rsplit(".", 1)[0]
_TTL = 10.0  # the panel redraws often: the pages are read again every 10 s at most
_WRAP = 80
_STEP_HELLO, _STEP_DECKS, _STEP_DONE = "HELLO", "DECKS", "DONE"
NO_FIRST_RUN = "BANANADECK_NO_FIRST_RUN"  # environment variable: never open by itself (tests)
_CONNECT_WAIT = 600.0  # Stream Deck app: how long the plugin is awaited after the installation

Json = dict[str, Any]


class _Known:
    """What was last read: the decks, the plugin settings that connect pages, and when."""

    decks: list[dp.Deck] = []
    settings: Json = {}
    at: float | None = None
    error: str | None = None
    asked: bool = False  # Elgato app: a first read was scheduled
    expanded: set[str] = set()


# Blender does not keep the strings of a dynamic enum alive.
_step_items: list[tuple[str, str, str]] = []


def _prefs(context: bpy.types.Context) -> bpy.types.AddonPreferences | None:
    addon = context.preferences.addons.get(_ADDON)
    return addon.preferences if addon else None


def saved_pages_off(prefs: bpy.types.AddonPreferences | None) -> dict[str, tuple[int, ...]]:
    """The choice kept in the add-on preferences."""
    try:
        raw = json.loads(prefs.plugin_pages_off) if prefs and prefs.plugin_pages_off else {}
    except ValueError:
        raw = {}
    return dp.parse_pages_off(raw)


def _saved_choice(prefs: bpy.types.AddonPreferences | None) -> dp.Choice:
    decks_off = tuple(d for d in prefs.plugin_decks_off.split(",") if d) if prefs else ()
    return dp.Choice(decks_off, saved_pages_off(prefs))


def read(context: bpy.types.Context) -> list[dp.Deck]:
    """Read the Stream Decks and their pages now. Raises ProfileError with a line for the user."""
    host = environment(refresh=True).host
    _Known.at, _Known.error = time.monotonic(), None
    try:
        if host.is_opendeck:
            if host.plugins_dir is None:
                raise ProfileError("OpenDeck not found")
            config = host.plugins_dir.parent
            _Known.settings = dict(opendeck.read_settings(config, p.PLUGIN_DIR))
            _Known.decks = dp.opendeck_decks(
                config, p.PLUGIN_DIR, host.devices, host.models, _saved_choice(_prefs(context))
            )
        else:
            state = _ask_plugin(None)
            _Known.settings = dp.tables_to_settings(state.get("globals") or {})
            _Known.decks = dp.plugin_decks(state)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        _Known.decks, _Known.error = [], str(exc)
        raise ProfileError(str(exc)) from exc
    return _Known.decks


def _ask_plugin(changes: Json | None) -> Json:
    transport = plugin_transport()
    if transport is None or not transport.is_active:
        raise ProfileError("The BananaDeck bridge is stopped")
    return dp.check_reply(transport.plugin_settings(changes))


def _apply(context: bpy.types.Context, choice: dp.Choice) -> list[str]:
    """Save the choice and put it in effect. Returns notes for the user."""
    prefs = _prefs(context)
    if prefs is not None:
        prefs.plugin_decks_off = ",".join(choice.decks_off)
        prefs.plugin_pages_off = json.dumps(choice.settings()["pages_off"])
    host = environment(refresh=True).host
    notes: list[str] = []
    if not host.is_opendeck:
        _ask_plugin(choice.settings())
        notes.append(
            "A page left out stays in the profile of the Stream Deck app, it is only not shown "
            "any more"
        )
    elif host.plugins_dir is not None:
        config = host.plugins_dir.parent
        done = dp.apply_opendeck(
            config, p.PLUGIN_DIR, choice, host.devices, host.models, opendeck.is_running()
        )
        if host.installed_version:
            opendeck.refresh_settings(p.PLUGIN_DIR)
        if done.copied:
            notes.append(
                f"{_count(sum(done.copied.values()), 'page')} added. If OpenDeck does not list "
                "them, restart it"
            )
        if done.backup:
            notes.append(
                f"{_count(sum(done.moved.values()), 'page')} taken away, moved to {done.backup}"
            )
        if done.kept:
            notes.append(
                f"{_count(sum(done.kept.values()), 'page')} left out are not shown any more. "
                "Their files stay while OpenDeck runs: quit it and apply again to move them away"
            )
    _Known.at, _Known.asked = None, False
    return notes


def _apply_settings(changes: Json) -> None:
    """Change settings of the plugin that are not the choice of pages (connections)."""
    host = environment(refresh=True).host
    if not host.is_opendeck:
        _ask_plugin(changes)
    elif host.plugins_dir is not None:
        opendeck.update_settings(host.plugins_dir.parent, p.PLUGIN_DIR, changes)
        opendeck.refresh_settings(p.PLUGIN_DIR)
    _Known.at, _Known.asked = None, False


# --------------------------------------------------------------------------- assistant


class BCB_PG_setup_deck(bpy.types.PropertyGroup):
    device: bpy.props.StringProperty()  # type: ignore[valid-type]
    label: bpy.props.StringProperty()  # type: ignore[valid-type]
    use: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Blender pages on this Stream Deck",
        description="Unchecked: this Stream Deck is left alone, its pages are kept as they are",
        default=True,
    )


class BCB_PG_setup_page(bpy.types.PropertyGroup):
    deck: bpy.props.IntProperty()  # type: ignore[valid-type]
    number: bpy.props.IntProperty()  # type: ignore[valid-type]
    label: bpy.props.StringProperty()  # type: ignore[valid-type]
    kind: bpy.props.StringProperty()  # type: ignore[valid-type]
    use: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Page on this Stream Deck",
        description=(
            "Unchecked: the page is not on this Stream Deck. In its mode or editor, the deck "
            "keeps the page it shows"
        ),
        default=True,
    )


def _steps(self: bpy.types.OperatorProperties) -> list[tuple[str, str, str]]:
    steps = [(_STEP_HELLO, "Hello", "What BananaDeck installs")] if self.welcome else []
    steps.append(
        (_STEP_DECKS, "Stream Decks", "Choose the Stream Decks that get the Blender pages")
    )
    for index, deck in enumerate(self.decks):
        if deck.use:
            steps.append((f"D{index}", deck.label, f"Choose the pages of {deck.label}"))
    if self.welcome:
        steps.append((_STEP_DONE, "Install", "What will be installed"))
    else:
        steps.append((_STEP_DONE, "Summary", "What will be done"))
    return steps


def _list_steps(
    self: bpy.types.OperatorProperties, _context: bpy.types.Context | None
) -> list[tuple[str, str, str]]:
    global _step_items
    _step_items = _steps(self)
    return _step_items


def _move(self: bpy.types.OperatorProperties, prop: str, by: int) -> None:
    if not getattr(self, prop):
        return
    setattr(self, prop, False)  # it is a button, not a setting
    names = [step[0] for step in _steps(self)]
    index = names.index(self.step) if self.step in names else 0
    self.step = names[max(0, min(len(names) - 1, index + by))]


def _pick(self: bpy.types.OperatorProperties, prop: str, kinds: tuple[str, ...]) -> None:
    """Check the pages of the deck shown whose kind is in `kinds`, uncheck the others."""
    if not getattr(self, prop):
        return
    setattr(self, prop, False)
    for page in self.pages:
        if self.step == f"D{page.deck}":
            page.use = page.kind in kinds


_ALL = (dp.MODE, dp.EDITOR, dp.CUSTOM)


class BCB_OT_setup_pages(bpy.types.Operator):
    bl_idname = "bcb.setup_pages"
    bl_label = "Choose decks and pages"
    bl_description = (
        "Choose the Stream Decks that get the Blender pages, and the pages of each one. In a "
        "mode or an editor whose page is left out, the deck keeps the page it shows"
    )

    decks: bpy.props.CollectionProperty(type=BCB_PG_setup_deck)  # type: ignore[valid-type]
    pages: bpy.props.CollectionProperty(type=BCB_PG_setup_page)  # type: ignore[valid-type]
    step: bpy.props.EnumProperty(name="Step", items=_list_steps)  # type: ignore[valid-type]
    go_back: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Back", update=lambda self, _: _move(self, "go_back", -1)
    )
    go_next: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Next", update=lambda self, _: _move(self, "go_next", 1)
    )
    pick_all: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="All", description="Every page", update=lambda self, _: _pick(self, "pick_all", _ALL)
    )
    pick_modes: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Modes only",
        description="The pages of the modes, without those of the editors",
        update=lambda self, _: _pick(self, "pick_modes", (dp.MODE,)),
    )
    pick_none: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="None", description="No page", update=lambda self, _: _pick(self, "pick_none", ())
    )
    install_after: bpy.props.BoolProperty(  # type: ignore[valid-type]
        description="Continue with “Install everything” once the choice is made",
        default=False,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    welcome: bpy.props.BoolProperty(  # type: ignore[valid-type]
        description="First installation: a welcome step first, the installation as the last step",
        default=False,
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        if self.welcome:
            return self._invoke_welcome(context)
        try:
            decks = read(context)
        except ProfileError as exc:
            return fail(self, str(exc))
        if not decks:
            host = environment().host
            return fail(
                self,
                f"No Stream Deck found: plug it in and open {host.name}"
                + ("" if host.is_opendeck else ", with the BananaDeck plugin installed"),
            )
        self._fill(decks)
        self.step = _STEP_DECKS
        return context.window_manager.invoke_props_dialog(
            self,
            width=680,
            title="Stream Decks and Blender pages",
            confirm_text="Continue" if self.install_after else "Apply",
        )

    def _fill(self, decks: list[dp.Deck]) -> None:
        self.decks.clear()
        self.pages.clear()
        for index, deck in enumerate(decks):
            item = self.decks.add()
            item.device, item.label, item.use = deck.id, deck.label, deck.on
            for page in deck.pages:
                row = self.pages.add()
                row.deck, row.number, row.kind = index, page.number, page.kind
                row.label = f"{page.number} {page.name}"
                row.use = page.wanted

    def _invoke_welcome(self, context: bpy.types.Context) -> set[str]:
        """First installation. The decks may not be known yet: the Stream Deck app only tells
        them through the plugin, which is not installed. They are then chosen right after."""
        mark_first_run()
        try:
            decks = read(context)
        except ProfileError:
            decks = []
        self._fill(decks)
        self.step = _STEP_HELLO
        return context.window_manager.invoke_props_dialog(
            self, width=680, title="Welcome to BananaDeck", confirm_text="Install"
        )

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        layout.row().prop(self, "step", expand=True)
        layout.separator()
        if self.step == _STEP_HELLO:
            self._draw_hello(layout)
        elif self.step == _STEP_DECKS:
            self._draw_decks(layout)
        elif self.step == _STEP_DONE and self.welcome:
            self._draw_install(layout, context)
        elif self.step == _STEP_DONE:
            self._draw_summary(layout)
        else:
            self._draw_pages(layout, int(self.step[1:]))
        layout.separator()
        names = [step[0] for step in _steps(self)]
        row = layout.row()
        back = row.row()
        back.enabled = self.step != names[0]
        back.prop(self, "go_back", toggle=True, icon="BACK")
        forward = row.row()
        forward.enabled = self.step != names[-1]
        forward.prop(self, "go_next", toggle=True, icon="FORWARD")

    def _draw_hello(self, layout: bpy.types.UILayout) -> None:
        env = environment()
        layout.label(
            text="Hello! BananaDeck puts Blender on your Stream Deck.", icon_value=logo.icon()
        )
        for line in (
            "This assistant installs the Stream Deck plugin and the Blender pages: one page per "
            "mode and per editor, shown by themselves while you work.",
            "You choose the Stream Decks, then the pages of each one, and the last step installs "
            "everything. Nothing is installed before you press “Install”.",
            "Everything can be changed later in the preferences of the add-on.",
        ):
            _lines(layout, line, "DOT")
        row = layout.box().row()
        row.label(text=env.platform.label, icon="DESKTOP")
        row.label(
            text=f"{env.host.name} " + ("found" if env.host.installed else "missing"),
            icon="CHECKMARK" if env.host.installed else "ERROR",
        )
        if not env.host.installed:
            _lines(
                layout,
                f"Install {env.host.name} first, then open this assistant again from the "
                "preferences of the add-on.",
                "ERROR",
            )
            layout.operator(
                "wm.url_open", text=f"Install {env.host.name}", icon="URL"
            ).url = env.host.install_url

    def _draw_install(self, layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
        from .installer.ui import _options

        plan = p.make_plan(environment(), _options(context))
        if not plan.blockers and not plan.runnable:
            layout.label(text="Everything is already installed", icon="CHECKMARK")
        else:
            layout.label(text="“Install” does this on this computer:")
        for step in plan.steps:
            if step.done:
                continue
            box = layout.box()
            box.label(text=step.title, icon="LAYER_ACTIVE")
            for detail in step.details:
                _lines(box, detail, "BLANK1")
        for note in plan.notes:
            _lines(layout, note, "INFO")
        for blocker in plan.blockers:
            _lines(layout, blocker, "ERROR")
        _lines(
            layout,
            "This window closes when the installation starts. Its progress is shown in the "
            "status bar at the bottom of Blender, and in the preferences of the add-on.",
            "INFO",
        )

    def _draw_decks(self, layout: bpy.types.UILayout) -> None:
        if not self.decks:
            host = environment().host
            if host.is_opendeck:
                text = (
                    "No Stream Deck is known to OpenDeck yet. Once one is plugged in, choose its "
                    "pages with “Choose decks and pages” in the preferences of the add-on."
                )
            else:
                text = (
                    "The Stream Deck app tells which Stream Decks are plugged in through the "
                    "plugin, which is not installed yet. The choice of the Stream Decks and of "
                    "their pages opens by itself right after the installation."
                )
            _lines(layout, text, "INFO")
            return
        layout.label(text="Stream Decks that get the Blender pages:")
        column = layout.box().column(align=True)
        for deck in self.decks:
            column.prop(deck, "use", text=deck.label)
        layout.label(text="An unchecked Stream Deck is left alone", icon="INFO")

    def _draw_pages(self, layout: bpy.types.UILayout, index: int) -> None:
        row = layout.row(align=True)
        row.label(text=f"Pages of {self.decks[index].label}:")
        for prop in ("pick_all", "pick_modes", "pick_none"):
            row.prop(self, prop, toggle=True)
        mine = [page for page in self.pages if page.deck == index]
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

    def _draw_summary(self, layout: bpy.types.UILayout) -> None:
        column = layout.box().column(align=True)
        for index, deck in enumerate(self.decks):
            if not deck.use:
                column.label(text=f"{deck.label}: left alone", icon="CHECKBOX_DEHLT")
                continue
            mine = [page for page in self.pages if page.deck == index]
            chosen = sum(page.use for page in mine)
            column.label(
                text=f"{deck.label}: {chosen} of {_count(len(mine), 'page')}",
                icon="CHECKBOX_HLT" if chosen else "ERROR",
            )
        host = environment().host
        lines = ["In a mode or an editor whose page is left out, the deck keeps the page it shows"]
        if host.is_opendeck:
            lines.append(
                "Pages taken away are moved to a backup folder if OpenDeck is closed, your keys "
                "are not lost"
            )
        else:
            lines.append(
                "Stream Deck app: the profile keeps every page, only the chosen ones are shown"
            )
        if self.install_after:
            lines.append("Next: the list of what “Install everything” does, to confirm")
        for line in lines:
            for i, part in enumerate(textwrap.wrap(line, _WRAP)):
                layout.label(text=part, icon="INFO" if i == 0 else "BLANK1")

    def execute(self, context: bpy.types.Context) -> set[str]:
        if self.welcome and not self.decks:
            return self._install(context, choose_after=not environment().host.is_opendeck)
        choice = choice_of_rows(self.decks, self.pages)
        if isinstance(choice, str):
            return fail(self, choice)
        try:
            notes = _apply(context, choice)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.exception("choice of pages failed")
            return fail(self, f"Choice not saved: {exc}")
        used = len(self.decks) - len(choice.decks_off)
        result = finish(self, f"Blender pages chosen for {_count(used, 'Stream Deck')}", notes)
        if self.welcome:
            return self._install(context, choose_after=False)
        if self.install_after:
            bpy.ops.bcb.full_install("INVOKE_DEFAULT")
        return result

    def _install(self, context: bpy.types.Context, choose_after: bool) -> set[str]:
        """Last step of the first installation: what it does was shown, it starts at once."""
        from .installer.ui import _options

        plan = p.make_plan(environment(refresh=True), _options(context))
        if plan.blockers:
            return fail(self, plan.blockers[0])
        if not plan.runnable:
            self.report({"INFO"}, "Everything is already installed")
            return {"FINISHED"}
        if choose_after:
            after_install(choose_when_connected)
        bpy.ops.bcb.full_install("INVOKE_DEFAULT", confirmed=True)
        return {"FINISHED"}


# --------------------------------------------------------------------------- first run


def _lines(layout: bpy.types.UILayout, text: str, icon: str = "NONE") -> None:
    for index, part in enumerate(textwrap.wrap(text, _WRAP) or [""]):
        layout.label(text=part, icon=icon if index == 0 else "BLANK1")


def choice_of_rows(decks: Any, pages: Any) -> dp.Choice | str:  # noqa: ANN401 - bpy collections
    """The choice checked in the assistant, or the line that says what is wrong with it."""
    # Pages left out on a deck that is now left alone are remembered for when it comes back.
    before = dp.choice_of(_Known.decks).pages_off
    decks_off = tuple(deck.device for deck in decks if not deck.use)
    pages_off = {device: off for device, off in before.items() if device in decks_off}
    for index, deck in enumerate(decks):
        if not deck.use:
            continue
        mine = [page for page in pages if page.deck == index]
        off = tuple(page.number for page in mine if not page.use)
        if len(off) == len(mine):
            return f"Choose at least one page for {deck.label}, or uncheck it"
        if off:
            pages_off[deck.device] = off
    return dp.Choice(decks_off, pages_off)


# Shared with the first installation assistant.
lines = _lines


def _config_dir() -> Path | None:
    try:
        return Path(bpy.utils.user_resource("CONFIG"))
    except (TypeError, ValueError, OSError):
        return None


def mark_first_run() -> None:
    config = _config_dir()
    if config is not None:
        first_run.mark(config)


def _open(welcome: bool) -> bool:
    """Open the assistant from a timer, which has no window of its own."""
    windows = bpy.context.window_manager.windows
    if not windows:
        return False
    try:
        with bpy.context.temp_override(window=windows[0]):
            bpy.ops.bcb.setup_pages("INVOKE_DEFAULT", welcome=welcome)
    except RuntimeError as exc:  # e.g. no Stream Deck yet: said in the preferences too
        log.info("assistant not opened: %s", exc)
    return True


_tries = 0


def _first_run_timer() -> float | None:
    global _tries
    config = _config_dir()
    if config is None:
        return None
    if not first_run.is_first(config, environment().host.installed_version):
        first_run.mark(config)  # an update: nothing is opened, now or later
        return None
    _tries += 1
    from . import first_install_ui

    # In the Preferences window, which a missed click does not close; else the dialog.
    if first_install_ui.open_window() or _open(welcome=True):
        first_run.mark(config)  # offered once, whatever is answered
    elif _tries < 10:
        return 1.0  # Blender has no window yet
    return None


def schedule_first_run() -> None:
    """Called when the add-on is enabled: the assistant opens by itself the first time only."""
    global _tries
    if bpy.app.background or os.environ.get(NO_FIRST_RUN):
        return
    _tries = 0
    if not bpy.app.timers.is_registered(_first_run_timer):
        bpy.app.timers.register(_first_run_timer, first_interval=1.5)


def cancel_first_run() -> None:
    for timer in (_first_run_timer, _connected_timer):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)


_waiting_since = 0.0


def _connected_timer() -> float | None:
    if time.monotonic() - _waiting_since > _CONNECT_WAIT:
        return None
    transport = plugin_transport()
    if transport is None or not transport.is_active or not transport.plugin_connected:
        return 2.0
    _open(welcome=False)
    return None


def choose_when_connected() -> None:
    """Stream Deck app, first installation: the decks are only known once the plugin talks to
    Blender. The choice of decks and pages opens then, by itself."""
    global _waiting_since
    _waiting_since = time.monotonic()
    if not bpy.app.timers.is_registered(_connected_timer):
        bpy.app.timers.register(_connected_timer, first_interval=2.0)


apply_choice = _apply


# --------------------------------------------------------------------------- one page


class BCB_OT_page_remove(bpy.types.Operator):
    bl_idname = "bcb.page_remove"
    bl_label = "Take this page away"
    bl_description = (
        "Take this page away from this Stream Deck. In its mode or editor, the deck keeps the "
        "page it shows. “Choose decks and pages” puts it back"
    )
    bl_options = {"INTERNAL"}

    device: bpy.props.StringProperty()  # type: ignore[valid-type]
    number: bpy.props.IntProperty()  # type: ignore[valid-type]

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event) -> set[str]:
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            decks = read(context)
            deck = next((d for d in decks if d.id == self.device), None)
            if deck is None:
                raise ProfileError("This Stream Deck is not there any more")
            if [page.number for page in deck.wanted] == [self.number]:
                raise ProfileError(
                    "It is the last page of this Stream Deck: uncheck the deck instead, in "
                    "“Choose decks and pages”"
                )
            choice = dp.with_page(dp.choice_of(decks), self.device, self.number, False)
            notes = _apply(context, choice)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.exception("page not taken away")
            return fail(self, f"Page not taken away: {exc}")
        return finish(self, f"Page {self.number} taken away from {deck.label}", notes)


class BCB_OT_page_edit(bpy.types.Operator):
    bl_idname = "bcb.page_edit"
    bl_label = "Modes and editors of this page"
    bl_description = (
        "Choose the modes and editors that show this page. It is the same on every Stream Deck"
    )
    bl_options = {"INTERNAL"}

    number: bpy.props.IntProperty()  # type: ignore[valid-type]
    title: bpy.props.StringProperty()  # type: ignore[valid-type]
    modes: bpy.props.BoolVectorProperty(size=len(pages.MODES))  # type: ignore[valid-type]
    editors: bpy.props.BoolVectorProperty(size=len(pages.EDITORS))  # type: ignore[valid-type]

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        try:
            read(context)
        except ProfileError as exc:
            return fail(self, str(exc))
        modes, editors = dp.connected_keys(_Known.settings, self.number)
        self.modes = tuple(key in modes for key, _, _ in pages.MODES)
        self.editors = tuple(key in editors for key, _, _ in pages.EDITORS)
        return context.window_manager.invoke_props_dialog(
            self, width=620, title=f"Page {self.title or self.number}", confirm_text="Save"
        )

    def draw(self, _context: bpy.types.Context) -> None:
        layout = self.layout
        for title, prop, table in (
            ("Show it in these modes:", "modes", pages.MODES),
            ("Show it when the mouse is over these editors:", "editors", pages.EDITORS),
        ):
            layout.label(text=title)
            grid = layout.box().grid_flow(row_major=True, columns=3, align=True)
            for index, (_, label, _) in enumerate(table):
                grid.prop(self, prop, index=index, text=label)
        layout.label(text="A mode or an editor shows one page: checking it here moves it here",
                     icon="INFO")

    def execute(self, _context: bpy.types.Context) -> set[str]:
        modes = [m for m, on in zip(pages.MODES, self.modes, strict=True) if on]
        editors = [e for e, on in zip(pages.EDITORS, self.editors, strict=True) if on]
        try:
            changes = dp.connect_page(
                _Known.settings, self.number, [m[0] for m in modes], [e[0] for e in editors]
            )
            _apply_settings(changes)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.exception("page not changed")
            return fail(self, f"Page not changed: {exc}")
        shown = ", ".join(label for _, label, _ in (*modes, *editors))
        name = self.title or str(self.number)
        return finish(
            self, f"Page {name} " + (f"shown for {shown}" if shown else "shown for nothing"), []
        )


class BCB_OT_follow_editors(bpy.types.Operator):
    bl_idname = "bcb.follow_editors"
    bl_label = "Pages follow"
    bl_description = (
        "What changes the page of the Stream Decks: the Blender mode only, or the mode and the "
        "editor under the mouse"
    )
    bl_options = {"INTERNAL"}

    editors: bpy.props.BoolProperty()  # type: ignore[valid-type]

    def execute(self, _context: bpy.types.Context) -> set[str]:
        try:
            _apply_settings({dp.FOLLOW_EDITORS: self.editors})
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.exception("setting not changed")
            return fail(self, f"Setting not changed: {exc}")
        _Known.settings = {**_Known.settings, dp.FOLLOW_EDITORS: self.editors}
        what = "the modes and the editors" if self.editors else "the modes only"
        return finish(self, f"Pages follow {what}", [])


class BCB_OT_deck_expand(bpy.types.Operator):
    bl_idname = "bcb.deck_expand"
    bl_label = "Show the pages"
    bl_description = "Show or hide the pages of this Stream Deck"
    bl_options = {"INTERNAL"}

    device: bpy.props.StringProperty()  # type: ignore[valid-type]

    def execute(self, _context: bpy.types.Context) -> set[str]:
        _Known.expanded ^= {self.device}
        return {"FINISHED"}


class BCB_OT_refresh_pages(bpy.types.Operator):
    bl_idname = "bcb.refresh_pages"
    bl_label = "Refresh"
    bl_description = "Read the Stream Decks and their pages again"
    bl_options = {"INTERNAL"}

    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            read(context)
        except ProfileError as exc:
            self.report({"WARNING"}, str(exc))
        return {"FINISHED"}


# --------------------------------------------------------------------------- panel


def _first_read() -> None:
    """Elgato app: asking the plugin waits for its answer, never done while drawing."""
    try:
        read(bpy.context)
    except ProfileError:
        pass
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "PREFERENCES":
                area.tag_redraw()


def _known(context: bpy.types.Context) -> list[dp.Deck]:
    """Decks for the panel. OpenDeck: read from its files, at most every `_TTL` seconds."""
    host = environment().host
    if host.is_opendeck:
        if _Known.at is None or time.monotonic() - _Known.at > _TTL:
            try:
                read(context)
            except ProfileError:
                pass
        return _Known.decks
    transport = plugin_transport()
    connected = bool(transport is not None and transport.is_active and transport.plugin_connected)
    if not connected:
        _Known.decks, _Known.at, _Known.asked = [], None, False
    elif _Known.at is None and not _Known.asked:
        _Known.asked = True
        bpy.app.timers.register(_first_read, first_interval=0.1)
    return _Known.decks


def draw_pages(box: bpy.types.UILayout, context: bpy.types.Context) -> None:
    host = environment().host
    decks = _known(context)
    header = box.row()
    header.enabled = host.installed
    header.operator(BCB_OT_setup_pages.bl_idname, icon="PRESET")
    header.operator(BCB_OT_refresh_pages.bl_idname, text="", icon="FILE_REFRESH")
    if not decks:
        if _Known.error:
            text = _Known.error
        elif host.is_opendeck:
            text = "No Stream Deck known to OpenDeck yet"
        else:
            text = "Open the Stream Deck app, with the plugin installed, to see your pages"
        for index, part in enumerate(textwrap.wrap(text, _WRAP)):
            box.label(text=part, icon="INFO" if index == 0 else "BLANK1")
        return
    follow = box.row(align=True)
    follow.label(text="Pages follow:")
    editors = dp.follows_editors(_Known.settings)
    for text, value in (("Modes only", False), ("Modes and editors", True)):
        follow.operator(
            BCB_OT_follow_editors.bl_idname, text=text, depress=editors is value
        ).editors = value
    if _Known.settings.get("follow") is False:
        box.label(text="Page switching is turned off in the settings of the plugin", icon="INFO")
    for deck in decks:
        open_ = deck.id in _Known.expanded
        row = box.row(align=True)
        row.operator(
            BCB_OT_deck_expand.bl_idname,
            text="",
            icon="DOWNARROW_HLT" if open_ else "RIGHTARROW",
            emboss=False,
        ).device = deck.id
        if not deck.on:
            row.label(text=f"{deck.label}: left alone")
            continue
        row.label(text=f"{deck.label}: {len(deck.wanted)} of {_count(len(deck.pages), 'page')}")
        if not open_:
            continue
        column = box.column(align=True)
        for page in deck.wanted:
            line = column.row(align=True)
            split = line.split(factor=0.38)
            split.label(text=f"{page.number} {page.name}", icon="DOT")
            shown = ", ".join(page.shown_for) or "no mode or editor"
            if not page.present:
                shown += " (created when first shown)"
            split.label(text=shown if len(shown) <= 60 else shown[:59] + "…")
            edit = line.operator(BCB_OT_page_edit.bl_idname, text="", icon="OPTIONS")
            edit.number, edit.title = page.number, f"{page.number} {page.name}"
            remove = line.operator(BCB_OT_page_remove.bl_idname, text="", icon="X")
            remove.device, remove.number = deck.id, page.number
        left_out = len(deck.pages) - len(deck.wanted)
        if left_out:
            column.label(
                text=f"{_count(left_out, 'page')} left out: “Choose decks and pages” adds them",
                icon="BLANK1",
            )


CLASSES = (
    BCB_PG_setup_deck,
    BCB_PG_setup_page,
    BCB_OT_setup_pages,
    BCB_OT_page_remove,
    BCB_OT_page_edit,
    BCB_OT_follow_editors,
    BCB_OT_deck_expand,
    BCB_OT_refresh_pages,
)
