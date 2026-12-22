# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pages made to be shared with other people. PURE, NEVER imports bpy.

A shared file is a `.streamDeckProfile` like any other (profiles.py), or a zip of OpenDeck
pages, so it installs the same way, with two additions at the root of the archive:

- `bananadeck.json`: who made the pages and under which license (`Info`);
- `scripts/<name>.py`: the Python files that “Run custom script” keys run. In the pages, their
  path is `bananadeck-script:<name>.py`: the path on the author's computer, which holds their
  user name, never leaves it.

A script can do anything on the computer that runs it. So nothing here installs one on its
own: `install_scripts` writes them only when asked to, after the user has seen their code,
never over a file, and never runs them. Refused, the keys that need them are left out.
"""

from __future__ import annotations

import json
import os
import re
import sys
import zipfile
from collections import Counter
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import profiles
from .profiles import Key, Page, Profile, ProfileError

INFO_FILE = profiles.INFO_FILE
FORMAT = 1
LICENSE = "CC BY 4.0"
SCRIPT_ACTION = "jaipasdblazz.banana-deck.script"
SCRIPT_PREFIX = "bananadeck-script:"
SCRIPT_FOLDER = "scripts"

_MAX_SCRIPT = 512 * 1024
_MAX_SCRIPTS = 50
_MAX_TEXT = 600

Json = dict[str, Any]


@dataclass(slots=True)
class Info:
    """What `bananadeck.json` says, and the scripts that come with the pages."""

    name: str = ""
    author: str = ""
    description: str = ""
    license: str = LICENSE
    blender: str = ""  # version the pages were made with, such as “5.3”
    scripts: dict[str, str] = field(default_factory=dict)  # file name -> source

    @property
    def credit(self) -> str:
        by = f"by {self.author}" if self.author else "author not given"
        made = f", made with Blender {self.blender}" if self.blender else ""
        return f"Shared {by}, license {self.license or 'not given'}{made}"


def scripts_folder() -> Path:
    """Where received scripts go: next to the scripts made in the key settings, outside the
    plugin folder, in `banana-deck/scripts/shared` of the user's data folder."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "banana-deck" / "scripts" / "shared"


def _keys(profile: Profile) -> Iterator[tuple[Page, dict[Any, Key], Any, Key]]:
    for page in profile.pages:
        for group in (page.keys, page.dials):
            for at, key in list(group.items()):
                yield page, group, at, key


def _only(profile: Profile, numbers: Collection[int] | None) -> Profile:
    """A copy with the chosen pages; the others are emptied, so every page keeps its number."""
    pages = [
        Page(p.name, dict(p.keys), dict(p.dials)) if numbers is None or n in numbers else Page()
        for n, p in enumerate(profile.pages)
    ]
    while pages and pages[-1].blank:
        pages.pop()
    if not any(not p.blank for p in pages):
        raise ProfileError("No page chosen")
    return replace(profile, pages=pages, skipped=profile.skipped.copy())


def _script_name(path: str, taken: Collection[str]) -> str:
    stem = re.sub(r"[^A-Za-z0-9 _.-]+", "_", Path(path.replace("\\", "/")).stem).strip(" .")
    stem = stem[:60] or "script"
    name, n = f"{stem}.py", 2
    while name.lower() in {t.lower() for t in taken}:
        name, n = f"{stem} {n}.py", n + 1
    return name


def prepare(
    profile: Profile,
    numbers: Collection[int] | None,
    info: Info,
    home: Path | None = None,
    read: Callable[[Path], str] | None = None,
) -> tuple[Profile, Info, list[str]]:
    """The pages `numbers` ready to leave this computer, their info, and notes for the author.

    Script keys take the scripts with them. `home`: the user's folder, to find what else would
    give a path of this computer away.
    """
    read = read or (lambda path: path.read_text(encoding="utf-8"))
    shared = _only(profile, numbers)
    out = replace(info, license=info.license or LICENSE, scripts={})
    out.name = (info.name or profile.name).strip()[:80]
    out.author = info.author.strip()[:80]
    out.description = info.description.strip()[:_MAX_TEXT]
    notes: list[str] = []
    by_path: dict[str, str] = {}
    personal = 0
    own_library = 0
    for _, group, at, key in _keys(shared):
        settings = dict(key.settings)
        if key.uuid == SCRIPT_ACTION:
            path = str(settings.get("path") or "").strip()
            if not path or path.startswith(SCRIPT_PREFIX):
                del group[at]
                continue
            name = by_path.get(path)
            if name is None:
                try:
                    source = read(Path(path))
                except (OSError, UnicodeDecodeError):
                    shared.skipped[f"script not found: {Path(path).name}"] += 1
                    del group[at]
                    continue
                if len(source.encode()) > _MAX_SCRIPT or len(out.scripts) >= _MAX_SCRIPTS:
                    shared.skipped[f"script too large or too many: {Path(path).name}"] += 1
                    del group[at]
                    continue
                name = by_path[path] = _script_name(path, out.scripts)
                out.scripts[name] = source.replace("\r\n", "\n")
            settings["path"] = SCRIPT_PREFIX + name
        elif home is not None and _mentions(settings, str(home)):
            personal += 1
        if str(settings.get("asset_library_type") or "").upper() in ("CUSTOM", "LOCAL"):
            own_library += 1
        group[at] = replace(key, settings=settings)
    if not out.author:
        notes.append("No author: your name is shown with the pages you share")
    if out.scripts:
        names = ", ".join(sorted(out.scripts))
        notes.append(
            f"{_count(len(out.scripts), 'script')} included, readable by everyone: {names}"
        )
    if personal:
        notes.append(
            f"{_count(personal, 'key')} hold a path of your computer (your user name may be in "
            "it): check them before you send the file"
        )
    if own_library:
        notes.append(
            f"{_count(own_library, 'key')} use an asset of your own library: they only work "
            "for people who have it"
        )
    notes.extend(profiles.describe_skipped(shared.skipped))
    return shared, out, notes


def _mentions(value: object, needle: str) -> bool:
    if isinstance(value, str):
        return len(needle) > 3 and needle in value
    if isinstance(value, dict):
        return any(_mentions(v, needle) for v in value.values())
    if isinstance(value, list):
        return any(_mentions(v, needle) for v in value)
    return False


def write(
    profile: Profile, info: Info, target: Path, opendeck_plugins: Path | None = None
) -> Counter[str]:
    """Write the shared file: the profile, then its info and its scripts.

    A `.streamDeckProfile`, or a zip of OpenDeck pages when `opendeck_plugins`, the folder of
    the installed plugins, is given. Returns the keys left out while writing, by reason.
    """
    named = replace(profile, name=info.name or profile.name)
    skipped: Counter[str] = Counter()
    if opendeck_plugins is None:
        profiles.write_elgato(named, target)
    else:
        skipped = profiles.write_opendeck_archive(named, target, opendeck_plugins)
    described = {
        "format": FORMAT,
        "name": info.name,
        "author": info.author,
        "description": info.description,
        "license": info.license,
        "blender": info.blender,
        "scripts": sorted(info.scripts),
    }
    with zipfile.ZipFile(target, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(INFO_FILE, json.dumps(described, ensure_ascii=False, indent=1))
        for name, source in sorted(info.scripts.items()):
            archive.writestr(f"{SCRIPT_FOLDER}/{name}", source)
    return skipped


def read_info(file: Path) -> Info | None:
    """Info of a shared file; `None` for an ordinary profile.

    A script the file does not hold, or holds under a name that is not a plain `.py` file
    name, is left out: its keys will be too.
    """
    try:
        with zipfile.ZipFile(file) as archive:
            names = {n.replace("\\", "/"): n for n in archive.namelist()}
            if INFO_FILE not in names:
                return None
            raw = _limited(archive, names[INFO_FILE], 64 * 1024)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ProfileError("Unreadable description of the shared pages")
            version = data.get("format")
            if not isinstance(version, int) or version > FORMAT:
                raise ProfileError("These pages need a newer BananaDeck: update the add-on")
            info = Info(
                name=_text(data.get("name"), 80),
                author=_text(data.get("author"), 80),
                description=_text(data.get("description"), _MAX_TEXT),
                license=_text(data.get("license"), 40),
                blender=_text(data.get("blender"), 12),
            )
            listed = data.get("scripts")
            for name in (listed if isinstance(listed, list) else [])[:_MAX_SCRIPTS]:
                inside = f"{SCRIPT_FOLDER}/{name}"
                if not isinstance(name, str) or not _plain_script(name) or inside not in names:
                    continue
                source = _limited(archive, names[inside], _MAX_SCRIPT).decode("utf-8")
                info.scripts[name] = source.replace("\r\n", "\n")
            return info
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProfileError(f"Unreadable shared pages: {file.name} ({exc})") from exc


def _limited(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    if archive.getinfo(name).file_size > limit:
        raise ProfileError(f"File too large in the shared pages: {name}")
    return archive.read(name)


def _text(value: object, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _plain_script(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9 _.-]{0,70}\.py", name)) and ".." not in name


def script_keys(profile: Profile, numbers: Collection[int] | None = None) -> dict[str, int]:
    """Scripts the pages `numbers` ask for: file name -> number of keys."""
    wanted: dict[str, int] = {}
    for number, page in enumerate(profile.pages):
        if numbers is not None and number not in numbers:
            continue
        for key in (*page.keys.values(), *page.dials.values()):
            path = str(key.settings.get("path") or "")
            if key.uuid == SCRIPT_ACTION and path.startswith(SCRIPT_PREFIX):
                name = path.removeprefix(SCRIPT_PREFIX)
                wanted[name] = wanted.get(name, 0) + 1
    return wanted


# What a key does, from its settings: the action -> (word, setting that names it).
_KINDS = {
    "mode": ("mode", "mode"),
    "brush": ("brush", "name"),
    "operator": ("operator", "idname"),
    "radial": ("radial control", "control"),
    "shortcut": ("shortcut", ""),
    "script": ("script", "path"),
    "slot": ("slot", ""),
    "dial": ("dial", ""),
}
_SHOWN = 6


def _shortcut(settings: Json) -> str:
    held = [name.title() for name in ("ctrl", "shift", "alt", "oskey") if settings.get(name)]
    return " ".join([*held, str(settings.get("key") or "?")])


def describe(profile: Profile, numbers: Collection[int] | None = None) -> list[str]:
    """One line per page `numbers`: what its keys do, to read before installing them."""
    lines = []
    for number in profile.numbers:
        if numbers is not None and number not in numbers:
            continue
        page = profile.pages[number]
        kinds: dict[str, list[str]] = {}
        for key in (*page.keys.values(), *page.dials.values()):
            tail = key.uuid.rsplit(".", 1)[-1]
            word, setting = _KINDS.get(tail, (key.name or tail, ""))
            if not key.uuid.startswith(SCRIPT_ACTION.rsplit(".", 1)[0] + "."):
                word = f"{key.plugin_name or key.plugin or 'other plugin'}: {key.name or tail}"
            what = _shortcut(key.settings) if tail == "shortcut" else str(
                key.settings.get(setting) or ""
            )
            what = what.removeprefix(SCRIPT_PREFIX).strip()
            names = kinds.setdefault(word, [])
            names.append(what)
        parts = []
        for word, names in kinds.items():
            named = list(dict.fromkeys(n for n in names if n))
            more = f", +{len(named) - _SHOWN}" if len(named) > _SHOWN else ""
            detail = f" ({', '.join(named[:_SHOWN])}{more})" if named else ""
            parts.append(f"{_count(len(names), word)}{detail}")
        lines.append(f"{number} {page.name}".strip() + ": " + "; ".join(parts))
    return lines


def install_scripts(
    profile: Profile, info: Info | None, folder: Path, accepted: bool
) -> tuple[Profile, list[Path]]:
    """The profile with its script keys ready for this computer, and the files written.

    `accepted`: the user read the scripts and wants them. They go in `folder/<name of the
    pages>/`, each under a name that is free: a file is never replaced, and nothing is run.
    Otherwise, and for a script the file does not hold, the keys are left out and counted in
    `skipped`. An ordinary key keeps its settings, whatever they are.
    """
    out = _only(profile, None)
    scripts = info.scripts if info is not None else {}
    written: dict[str, Path] = {}
    target = folder / (_folder_name(info.name if info else "") or "shared")
    for _, group, at, key in _keys(out):
        path = str(key.settings.get("path") or "")
        if key.uuid != SCRIPT_ACTION or not path.startswith(SCRIPT_PREFIX):
            continue
        name = path.removeprefix(SCRIPT_PREFIX)
        source = scripts.get(name)
        if not accepted or source is None or not _plain_script(name):
            why = "script not installed" if source is not None else "script missing from the file"
            out.skipped[f"“{key.name or 'Run custom script'}”: {why}"] += 1
            del group[at]
            continue
        if name not in written:
            target.mkdir(parents=True, exist_ok=True)
            written[name] = _write_new(target, name, source)
        group[at] = replace(key, settings={**key.settings, "path": str(written[name])})
    return out, list(written.values())


def _write_new(folder: Path, name: str, source: str) -> Path:
    stem = name.removesuffix(".py")
    for n in range(1, 1000):
        path = folder / (f"{stem}.py" if n == 1 else f"{stem} {n}.py")
        try:
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(source)
        except FileExistsError:
            # The same script installed before: use it, write nothing.
            if path.read_text(encoding="utf-8", errors="replace") == source:
                return path
            continue
        return path
    raise ProfileError(f"Too many scripts named {name}")


def _folder_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _-]+", "_", name).strip(" ._")[:60]


def _count(number: int, what: str) -> str:
    return f"{number} {what}" if number == 1 else f"{number} {what}s"
