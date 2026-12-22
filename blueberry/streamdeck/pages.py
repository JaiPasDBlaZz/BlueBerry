# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""New pages of the “Blender” profile, connected to modes or editors. PURE, NEVER imports bpy.

OpenDeck only: in the Elgato app, a plugin can only show the pages it was shipped with.

A page is a file `profiles/<device>/Blender/<N> <name>.json`. The plugin shows page N when its
settings connect a mode or an editor to N; those settings are the same for every Stream Deck, so
the page gets the same number on each. Creating a file OpenDeck does not know yet is safe while
it is running.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import opendeck
from .profiles import ProfileError, _file_name, _load, _numbered

# (key in the plugin settings, label, default page). Same tables as the plugin (pages.rs).
# “SCULPT/MASK”: in Sculpt Mode, while the Mask brush or a mask tool is active.
MODES = (
    ("OBJECT", "Object", 0), ("EDIT", "Edit", 1), ("SCULPT", "Sculpt", 2),
    ("SCULPT/MASK", "Sculpt: Mask Tools", 40), ("POSE", "Pose", 3),
    ("WEIGHT_PAINT", "Weight Paint", 4), ("VERTEX_PAINT", "Vertex Paint", 5),
    ("TEXTURE_PAINT", "Texture Paint", 6), ("PAINT_GREASE_PENCIL", "Grease Pencil Draw", 7),
    ("EDIT_GREASE_PENCIL", "Grease Pencil Edit", 8),
    ("SCULPT_GREASE_PENCIL", "Grease Pencil Sculpt", 9),
    ("VERTEX_GREASE_PENCIL", "Grease Pencil Vertex", 10),
    ("WEIGHT_GREASE_PENCIL", "Grease Pencil Weight", 11), ("PARTICLE_EDIT", "Particle Edit", 12),
)
EDITORS = (
    ("GeometryNodeTree", "Geometry Nodes", 13), ("ShaderNodeTree", "Shader Editor", 14),
    ("CompositorNodeTree", "Compositor", 15), ("TextureNodeTree", "Texture Nodes", 16),
    ("IMAGE_EDITOR", "Image Editor", 17), ("UV", "UV Editor", 18),
    ("SEQUENCE_EDITOR", "Video Sequencer", 19), ("CLIP_EDITOR", "Movie Clip", 20),
    ("DOPESHEET", "Dope Sheet", 21), ("DOPESHEET/ACTION", "Action Editor", 35),
    ("DOPESHEET/SHAPEKEY", "Shape Key Editor", 36),
    ("DOPESHEET/GPENCIL", "Dope Sheet: Grease Pencil", 37), ("DOPESHEET/MASK", "Mask", 38),
    ("DOPESHEET/CACHEFILE", "Cache File", 39), ("TIMELINE", "Timeline", 22),
    ("FCURVES", "Graph Editor", 23), ("DRIVERS", "Drivers", 24), ("NLA_EDITOR", "NLA", 25),
    ("TEXT_EDITOR", "Text Editor", 26), ("CONSOLE", "Python Console", 27), ("INFO", "Info", 28),
    ("OUTLINER", "Outliner", 29), ("PROPERTIES", "Properties", 30), ("FILES", "File Browser", 31),
    ("ASSETS", "Asset Browser", 32), ("SPREADSHEET", "Spreadsheet", 33),
    ("PREFERENCES", "Preferences", 34),
)
# The plugin creates the missing pages below this number from its own.
FIRST_FREE = 41

COMMON, COPY, EMPTY = "COMMON", "COPY", "EMPTY"  # what a new page starts with

Json = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Created:
    number: int
    devices: tuple[str, ...]
    follows: bool  # the plugin switches pages (its “follow” setting)


def named(table: Sequence[tuple[str, str, int]], name: str) -> int | None:
    """Row of the mode or editor called `name`: a page called “Sculpt” is for Sculpt."""
    wanted = name.strip().casefold()
    return next((i for i, row in enumerate(table) if row[1].casefold() == wanted), None)


def followed_profile(config: Path, plugin_dir_name: str) -> str:
    """Profile whose pages the plugin shows."""
    name = opendeck.read_settings(config, plugin_dir_name).get("profile")
    valid = isinstance(name, str) and _file_name(name) == name
    return str(name) if name and valid else "Blender"


def decks_with_pages(
    config: Path, plugin_dir_name: str, devices: Sequence[str]
) -> tuple[str, ...]:
    """Stream Decks that follow Blender and already have its pages."""
    profile = followed_profile(config, plugin_dir_name)
    off = opendeck.read_decks_off(config, plugin_dir_name) or ()
    return tuple(
        d for d in devices
        if d not in off and any((config / "profiles" / d / profile).glob("*.json"))
    )


def create_page(
    config: Path,
    plugin_dir_name: str,
    devices: Sequence[str],
    name: str,
    modes: Collection[str],
    editors: Collection[str],
    start: str = COMMON,
) -> Created:
    """Add the page to each of `devices`, then connect it. Nothing existing is overwritten."""
    if not devices:
        raise ProfileError("No Stream Deck has the Blender pages yet: click “Install everything”")
    title = _file_name(name)
    if not title:
        raise ProfileError("Give the page a name")
    profile = followed_profile(config, plugin_dir_name)
    settings = opendeck.read_settings(config, plugin_dir_name)
    folders = {d: config / "profiles" / d / profile for d in devices}
    number = _free_number(config / "profiles", profile, settings)
    source = _connected_page(settings, modes, editors) if start == COPY else None

    written: list[Path] = []
    try:
        for device, folder in folders.items():
            images = config / "images" / device / profile
            page, icons = _first_content(folder, start, source)
            file = folder / f"{number} {title}.json"
            for context, origin in icons.items():
                if (images / origin / context).is_dir():
                    target = images / file.stem / context
                    shutil.copytree(images / origin / context, target, dirs_exist_ok=True)
            staging = folder.parent / f".bcb-{file.name}.new"
            written += [staging, file]
            staging.write_text(json.dumps(page, ensure_ascii=False, indent=2), encoding="utf-8")
            staging.rename(file)
        if modes or editors:
            opendeck.update_settings(
                config,
                plugin_dir_name,
                {
                    "modes": _pages(settings, "modes") | dict.fromkeys(modes, number),
                    "editors": _pages(settings, "editors") | dict.fromkeys(editors, number),
                },
            )
    except BaseException:
        for path in written:
            path.unlink(missing_ok=True)
        raise
    return Created(number, tuple(devices), settings.get("follow") is not False)


def _pages(settings: Json, group: str) -> Json:
    value = settings.get(group)
    return dict(value) if isinstance(value, dict) else {}


def _free_number(profiles: Path, profile: str, settings: Json) -> int:
    """Not used on any Stream Deck, even unplugged or left alone, nor by a connection."""
    used = {FIRST_FREE - 1}
    for file in profiles.glob(f"*/{profile}/*.json"):
        found = re.match(r"\d{1,6}", file.stem)
        if found:
            used.add(int(found[0]))
    for group in ("modes", "editors"):
        used.update(p for p in _pages(settings, group).values() if isinstance(p, int))
    return max(used) + 1


def _connected_page(
    settings: Json, modes: Collection[str], editors: Collection[str]
) -> int | None:
    """Page shown today for the first of the chosen modes or editors."""
    for table, group, chosen in ((MODES, "modes", modes), (EDITORS, "editors", editors)):
        for key, _, default in table:
            if key in chosen:
                page = _pages(settings, group).get(key, default)
                return page if isinstance(page, int) else None
    return None


def _first_content(folder: Path, start: str, source: int | None) -> tuple[Json, dict[str, str]]:
    """The page, and for each key kept (its `context`) the page whose icons it takes."""
    pages = {n: (f.stem, _load(f)) for n, _, f in _numbered(sorted(folder.glob("*.json")))}
    first = next(iter(pages.values()))[1]
    size = {kind: len(first.get(kind) or []) for kind in ("keys", "sliders")}
    page: Json = {"infobars": [], **{kind: [None] * n for kind, n in size.items()}}
    icons: dict[str, str] = {}
    if start == COPY and source in pages:
        stem, origin = pages[source]
        kept = [(k, i) for k in size for i in range(min(size[k], len(origin.get(k) or [])))]
    elif start != EMPTY and len(pages) > 1:
        stem, origin = next(iter(pages.values()))
        kept = [(k, i) for k in size for i in range(size[k]) if _same_everywhere(pages, k, i)]
    else:
        return page, icons
    for kind, index in kept:
        key = origin[kind][index]
        if key:
            page[kind][index] = key
            icons[str(key["context"])] = stem
    return page, icons


def _same_everywhere(pages: dict[int, tuple[str, Json]], kind: str, index: int) -> bool:
    """Toggle mode, Shift, Save, Undo…: the same key at the same place on every Blender page."""
    seen = []
    for number, (_, page) in pages.items():
        if number >= FIRST_FREE:
            continue  # pages made by the user may be empty
        slots = page.get(kind) or []
        key = slots[index] if index < len(slots) else None
        seen.append((key["action"]["uuid"], key.get("settings")) if key else None)
    return bool(seen) and seen[0] is not None and all(k == seen[0] for k in seen)
