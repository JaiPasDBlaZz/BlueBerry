# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""bpy data paths: syntax and roots. PURE. NEVER imports bpy.

A path is written exactly as in Python in Blender, relative to `bpy.context`
by default: `scene.frame_current`, `active_object.modifiers["Subdivision"].levels`,
`tool_settings.sculpt.brush.size`, `selected_objects[0].name`. Accepted prefixes:

- `bpy.context.` (optional, stripped);
- `bpy.data.`    : `bpy.data` root (e.g. `bpy.data.objects["Cube"].location`).

No custom names: every path is a real bpy expression. Area members
(`area`, `space_data`…) are read in the area UNDER THE MOUSE, as Blender does
for a shortcut (`area.ui_type` = hovered editor). Only calls allowed: the
read-only bpy functions of READ_ONLY_CALLS (e.g. the active tool:
`workspace.tools.from_space_view3d_mode(mode).idname`).

Resolution itself is done by Blender (`path_resolve`), see context/resolve.py.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from typing import Any, Literal

Root = Literal["context", "data"]

# Paths observable at once (watch / query.paths): capped so that a client cannot
# make Blender read thousands of paths on every tick.
MAX_WATCH_PATHS = 256
MAX_PATH_LENGTH = 512

_CONTEXT = "bpy.context."
_DATA = "bpy.data."

# Context members that depend on the area: read in the view UNDER THE MOUSE (a
# timer has no area: `space_data` is None there).
AREA_MEMBERS = frozenset({"space_data", "region_data", "area", "region"})

# bpy functions callable in a path: read-only, nothing else.
# `from_space_view3d_mode` is always called with create=False (does not create a tool).
READ_ONLY_CALLS = frozenset({"from_space_view3d_mode"})


def split_root(path: str) -> tuple[Root, str]:
    """`bpy.data.objects` -> ("data", "objects") ; `mode` -> ("context", "mode"). PURE."""
    path = path.strip()
    if path.startswith(_DATA):
        return "data", path[len(_DATA) :]
    if path.startswith(_CONTEXT):
        return "context", path[len(_CONTEXT) :]
    return "context", path


def unquoted(text: str, start: int = 0) -> Iterator[tuple[int, str]]:
    """(index, character) of `text` outside the quoted keys (`objects["Cube (1)"]`). PURE."""
    quote = ""
    escaped = False
    for i in range(start, len(text)):
        char = text[i]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        else:
            yield i, char


def call_start(path: str) -> int:
    """Index of the `(` of a function call, -1 without a call. PURE."""
    return next((i for i, char in unquoted(path) if char == "("), -1)


def head(path: str) -> str:
    """First link: `space_data.shading.type` -> `space_data`. PURE."""
    for i, char in enumerate(path):
        if char in ".[":
            return path[:i]
    return path


def needs_area(path: str) -> bool:
    """True if the (context-relative) path goes through the area (space_data…). PURE."""
    root, rest = split_root(path)
    return root == "context" and head(rest) in AREA_MEMBERS


def split_last(path: str) -> tuple[str, str | int]:
    """Split off the last link: (parent path, attribute | key | index). PURE.

    `a.b.c` -> ("a.b", "c") ; `a.loc[0]` -> ("a.loc", 0) ;
    `objects["Cube"]` -> ("objects", "Cube") ; `mode` -> ("", "mode").
    An attribute is returned as a bare str, a collection key as a str taken from the
    bracketed literal: the caller tells them apart via `is_subscript`.
    Raises ValueError if the syntax is invalid.
    """
    parent, last, _ = _split(path)
    return parent, last


def is_subscript(path: str) -> bool:
    """True if the last link is an index/key (`x[0]`, `x["k"]`). PURE."""
    return _split(path)[2]


def _split(path: str) -> tuple[str, str | int, bool]:
    path = path.strip()
    if not path:
        raise ValueError("empty path")
    depth = 0
    quote = ""
    cut = -1  # index of the last level-0 separator ('.' or '[')
    for i, char in enumerate(path):
        if quote:
            if char == quote and path[i - 1] != "\\":
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == "[":
            if depth == 0:
                cut = i
            depth += 1
        elif char == "(":
            depth += 1
        elif char in "])":
            depth -= 1
            if depth < 0:
                raise ValueError(f"extra closing bracket: {path!r}")
        elif char == "." and depth == 0:
            cut = i
    if depth or quote:
        raise ValueError(f"malformed path: {path!r}")
    if cut < 0:
        return "", path, False
    if path[cut] == ".":
        last = path[cut + 1 :]
        if not last.isidentifier():
            raise ValueError(f"invalid attribute: {last!r}")
        return path[:cut], last, False
    if not path.endswith("]"):
        raise ValueError(f"malformed path: {path!r}")
    try:
        key = ast.literal_eval(path[cut + 1 : -1])
    except (SyntaxError, ValueError) as exc:
        raise ValueError(f"invalid key in {path!r}") from exc
    if not isinstance(key, (str, int)) or isinstance(key, bool):
        raise ValueError(f"invalid key: {key!r}")
    return path[:cut], key, True


def parse_watch_paths(raw: Any) -> list[str] | None:
    """Validate the path list of a `watch` (None if invalid). PURE.

    Duplicates removed (order kept). Fine syntax (indices, keys) is left to
    Blender: an unresolvable path is simply `null`.
    """
    if not isinstance(raw, list) or len(raw) > MAX_WATCH_PATHS:
        return None
    if not all(isinstance(p, str) and 0 < len(p) <= MAX_PATH_LENGTH for p in raw):
        return None
    return list(dict.fromkeys(p.strip() for p in raw if p.strip()))
