# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""“New page” button of the preferences (OpenDeck). The work is done in pages.py, without bpy."""

from __future__ import annotations

import bpy

from ..core.logging import get_logger
from . import opendeck, pages
from .installer import plan as p
from .installer.ui import environment
from .profiles_ui import fail, finish

log = get_logger(__name__)

_DEFAULT_NAME = "New page"


def _connect_by_name(self: bpy.types.OperatorProperties, _context: bpy.types.Context) -> None:
    """A page named after a mode or an editor is connected to it."""
    for prop, table in (("modes", pages.MODES), ("editors", pages.EDITORS)):
        index = pages.named(table, self.page_name)
        if index is not None and not getattr(self, prop)[index]:
            getattr(self, prop)[index] = True


def _name_by_choice(self: bpy.types.OperatorProperties, _context: bpy.types.Context) -> None:
    """The first mode or editor checked names the page, unless it has a name already."""
    if self.page_name.strip() not in ("", _DEFAULT_NAME):
        return
    rows = zip((*pages.MODES, *pages.EDITORS), (*self.modes, *self.editors), strict=True)
    label = next((row[1] for row, on in rows if on), None)
    if label:
        self.page_name = label


class BCB_OT_new_page(bpy.types.Operator):
    bl_idname = "bcb.new_page"
    bl_label = "New page"
    bl_description = (
        "Add a page to the Blender pages of your Stream Decks and connect it to modes or editors: "
        "it is shown each time you use them"
    )

    page_name: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="Name",
        description="With the name of a mode or an editor (Sculpt…), the page is connected to it",
        default=_DEFAULT_NAME,
        update=_connect_by_name,
    )
    start: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Start with",
        items=(
            (pages.COMMON, "Common keys", "The keys of every page: Toggle mode, Shift, Save…"),
            (pages.COPY, "Copy of the current page", "The page shown today for the first choice"),
            (pages.EMPTY, "Nothing", "An empty page"),
        ),
    )
    modes: bpy.props.BoolVectorProperty(  # type: ignore[valid-type]
        size=len(pages.MODES), update=_name_by_choice
    )
    editors: bpy.props.BoolVectorProperty(  # type: ignore[valid-type]
        size=len(pages.EDITORS), update=_name_by_choice
    )

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        environment(refresh=True)
        self.page_name = _DEFAULT_NAME
        self.modes = (False,) * len(pages.MODES)
        self.editors = (False,) * len(pages.EDITORS)
        return context.window_manager.invoke_props_dialog(
            self, width=620, title="New page", confirm_text="Create"
        )

    def draw(self, _context: bpy.types.Context) -> None:
        layout = self.layout
        column = layout.column()
        column.use_property_split = True
        column.prop(self, "page_name")
        column.prop(self, "start")
        for title, prop, table in (
            ("Show it in these modes:", "modes", pages.MODES),
            ("Show it when the mouse is over these editors:", "editors", pages.EDITORS),
        ):
            layout.label(text=title)
            grid = layout.box().grid_flow(row_major=True, columns=3, align=True)
            for index, (_, label, _) in enumerate(table):
                grid.prop(self, prop, index=index, text=label)

    def execute(self, _context: bpy.types.Context) -> set[str]:
        host = environment(refresh=True).host
        if not host.is_opendeck or host.plugins_dir is None:
            return fail(self, "New pages need OpenDeck")
        config = host.plugins_dir.parent
        modes = [m for m, on in zip(pages.MODES, self.modes, strict=True) if on]
        editors = [e for e, on in zip(pages.EDITORS, self.editors, strict=True) if on]
        try:
            created = pages.create_page(
                config,
                p.PLUGIN_DIR,
                pages.decks_with_pages(config, p.PLUGIN_DIR, host.devices),
                self.page_name,
                [m[0] for m in modes],
                [e[0] for e in editors],
                self.start,
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.exception("new page failed")
            return fail(self, f"Page not created: {exc}")
        if modes or editors:
            opendeck.refresh_settings(p.PLUGIN_DIR)
        connected = ", ".join(label for _, label, _ in (*modes, *editors))
        notes = [f"Created on {p.deck_label(host, d)}" for d in created.devices]
        if not created.follows:
            notes.append("Page switching is turned off in the settings of the plugin")
        notes.append("Add its keys in OpenDeck. If the page is not in the list, restart OpenDeck")
        return finish(
            self,
            f"Page {created.number} “{self.page_name}” "
            + (f"connected to {connected}" if connected else "created, connected to nothing"),
            notes,
        )


CLASSES = (BCB_OT_new_page,)
