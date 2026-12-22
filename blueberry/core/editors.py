# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Catalog of Blender views (editors): identifier, label, shortcuts. PURE.

NEVER imports bpy. The bridge's single source for “where is the user” outside the
3D view: the Stream Deck switches to the page dedicated to the view under the mouse, and the
“Blender shortcut” action only offers the shortcuts of the chosen view.

Identifier = `bpy.types.Area.ui_type` (finer than `Area.type`: tells apart Shader /
Compositor / Geometry Nodes, Timeline / Dope Sheet, Graph / Drivers, Image / UV…).
All checked on Blender 5.3 (startup file screens + assignment of
`area.ui_type`). Keymap names missing from a version are ignored at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass

from .modes import KEYMAPS_BY_CONTEXT_MODE

# Shortcuts shared by animation editors (frame navigation, markers,
# key insertion…).
_ANIM = ("Animation Channels", "Animation", "Frames", "Markers")
_NODES = ("Node Editor", "Node Generic")
_FILES = ("File Browser", "File Browser Main", "File Browser Buttons")
_DOPESHEET = ("Dopesheet", "Dopesheet Generic", *_ANIM)
_GRAPH = ("Graph Editor", "Graph Editor Generic", *_ANIM)
_SEQUENCER = (
    "Video Sequence Editor", "Sequencer", "Sequencer Channels", "Preview", "Frames", "Markers"
)
_CLIP = (
    "Clip Editor", "Clip", "Clip Graph Editor", "Clip Dopesheet Editor", "Mask Editing", "Frames"
)
_IMAGE = ("Image", "Image Generic", "Image Paint")
# Global shortcuts (Ctrl+S, F3, fullscreen…): active everywhere, so NOT specific to
# a view. Offered only on request (`include_global`).
GLOBAL_KEYMAPS: tuple[str, ...] = ("Screen", "Window")
# 3D view: shortcuts of the view itself, in addition to those of the current mode.
_VIEW_3D_COMMON = ("3D View", "Object Non-modal", "Frames")

VIEW_3D = "VIEW_3D"


@dataclass(frozen=True, slots=True)
class Editor:
    """A Blender view identified by its `Area.ui_type`."""

    ui_type: str
    label: str
    space_type: str  # `Area.type` (underlying Blender space)
    keymaps: tuple[str, ...]  # from most specific to most general


EDITORS: tuple[Editor, ...] = (
    Editor(VIEW_3D, "3D View", "VIEW_3D", _VIEW_3D_COMMON),  # + keymaps of the current mode
    Editor("ShaderNodeTree", "Shader Editor", "NODE_EDITOR", _NODES),
    Editor("GeometryNodeTree", "Geometry Nodes", "NODE_EDITOR", _NODES),
    Editor("CompositorNodeTree", "Compositor", "NODE_EDITOR", _NODES),
    Editor("TextureNodeTree", "Texture Nodes", "NODE_EDITOR", _NODES),
    Editor("TIMELINE", "Timeline", "DOPESHEET_EDITOR", _DOPESHEET),
    Editor("DOPESHEET", "Dope Sheet", "DOPESHEET_EDITOR", _DOPESHEET),
    Editor("FCURVES", "Graph Editor", "GRAPH_EDITOR", _GRAPH),
    Editor("DRIVERS", "Drivers", "GRAPH_EDITOR", _GRAPH),
    Editor("NLA_EDITOR", "NLA", "NLA_EDITOR", ("NLA Editor", "NLA Generic", "NLA Tracks", *_ANIM)),
    Editor("SEQUENCE_EDITOR", "Video Sequencer", "SEQUENCE_EDITOR", _SEQUENCER),
    Editor("CLIP_EDITOR", "Movie Clip", "CLIP_EDITOR", _CLIP),
    Editor("IMAGE_EDITOR", "Image Editor", "IMAGE_EDITOR", _IMAGE),
    Editor("UV", "UV Editor", "IMAGE_EDITOR", ("UV Editor", "Image", "Image Generic")),
    Editor("TEXT_EDITOR", "Text Editor", "TEXT_EDITOR", ("Text", "Text Generic")),
    Editor("CONSOLE", "Python Console", "CONSOLE", ("Console",)),
    Editor("INFO", "Info", "INFO", ("Info",)),
    Editor("OUTLINER", "Outliner", "OUTLINER", ("Outliner",)),
    Editor("PROPERTIES", "Properties", "PROPERTIES", ("Property Editor",)),
    Editor("SPREADSHEET", "Spreadsheet", "SPREADSHEET", ("Spreadsheet Generic",)),
    Editor("FILES", "File Browser", "FILE_BROWSER", _FILES),
    Editor("ASSETS", "Asset Browser", "FILE_BROWSER", _FILES),
    Editor("PREFERENCES", "Preferences", "PREFERENCES", ("Preferences",)),
)

EDITOR_BY_UI_TYPE: dict[str, Editor] = {e.ui_type: e for e in EDITORS}


def keymap_names_for_editor(
    ui_type: str, context_mode: str | None = None, include_global: bool = False
) -> tuple[str, ...] | None:
    """Keymaps active in a view, from most specific to most general. None if view unknown.

    3D view: keymaps of mode `context_mode` (Sculpt, Edit Mesh…) then those of the view.
    `include_global` adds shortcuts valid everywhere (Screen, Window). PURE.
    """
    editor = EDITOR_BY_UI_TYPE.get(ui_type)
    if editor is None:
        return None
    names = editor.keymaps
    if ui_type == VIEW_3D and context_mode:
        names = KEYMAPS_BY_CONTEXT_MODE.get(context_mode, ()) + names
    return names + GLOBAL_KEYMAPS if include_global else names


def editors_schema() -> list[dict[str, str]]:
    """Serializable catalog (GET /editors). PURE."""
    return [{"ui_type": e.ui_type, "label": e.label, "space_type": e.space_type} for e in EDITORS]
