# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Move profiles between OpenDeck and the Elgato Stream Deck app. PURE, NEVER imports bpy.

The file exchanged with the Elgato app is a `.streamDeckProfile`, its own export format:
- OpenDeck -> Elgato: `read_opendeck` then `write_elgato`; the Elgato app opens the file.
- Elgato -> OpenDeck: `export_elgato` packs the app's profile as it is on disk (or the user
  exports it from the app), then `read_elgato` and `install_opendeck`.
- OpenDeck -> OpenDeck: `export_opendeck` zips the pages as OpenDeck keeps them, icons
  inside; `read_opendeck_archive` and `install_opendeck` on the other computer.

Formats, from OpenDeck 2.14's code and a profile exported by Stream Deck 7.6:
- OpenDeck has no pages. `profiles/<device>/<name>.json` is one profile, and the pages of a
  Blender profile are the files `profiles/<device>/<name>/<N> <page name>.json`. Icons chosen
  by the user are in `images/<device>/<profile>/<Keypad.N.0>/` (`image_override`); the other
  images are drawn by the plugins, which draw them again.
- Elgato: `<id>.sdProfile/manifest.json` lists the pages, `Profiles/<page id>/manifest.json`
  holds the keys (`"column,row"`) and `Images/` their icons. The “Default” page is an extra
  page outside the list.
- OpenDeck deletes the keys of plugins that are not installed when it loads a page, so those
  are left out, and reported.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
import zipfile
from collections import Counter
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PurePosixPath
from typing import Any, TypeVar

from .installer.plan import OLD_PLUGIN_UUIDS

EXTENSION = ".streamDeckProfile"
# Blender's file browser cuts each glob pattern to 15 characters, so the whole extension
# ("*.streamDeckProfile", 19) would match no file at all: the filter stops before that.
FILTER_GLOB = "*.streamDeckP*"
# What "Open profile" reads: that, and a zip of pages as OpenDeck keeps them.
OPEN_GLOB = f"{FILTER_GLOB};*.zip"
ARCHIVE_EXTENSION = ".zip"
# End of the name of a zip of OpenDeck pages, left out of the name of its profile.
ARCHIVE_SUFFIX = "-opendeck"
# At the root of a file of shared pages (share.py): who made them. Not a page.
INFO_FILE = "bananadeck.json"

_PLUGIN = "jaipasdblazz.banana-deck"
_SHORTCUT = f"{_PLUGIN}.shortcut"
_FOLLOWED_PROFILE = "Blender"  # the profile whose pages the plugin switches
_HOTKEY = "com.elgato.streamdeck.system.hotkey"
# Their plugins exist on one side only.
_OPENDECK_ONLY = ("opendeck", "com.amansprojects.starterpack")
_ELGATO_ONLY = "com.elgato."

_MAX_FILE = 32 * 1024 * 1024  # one file of an archive, unpacked
_MAX_PAGES = 500

Json = dict[str, Any]
_P = TypeVar("_P", bound=PurePath)


class ProfileError(ValueError):
    """The profile cannot be read or installed; the message is for the user."""


@dataclass(frozen=True, slots=True)
class Model:
    name: str
    elgato: str  # model id written by the Elgato app
    columns: int
    rows: int
    dials: int = 0

    @property
    def keys(self) -> int:
        return self.columns * self.rows


MODELS = {
    m.name: m
    for m in (
        Model("XL", "20GAT9901", 8, 4),
        Model("Standard", "20GBA9901", 5, 3),
        Model("Mini", "20GAI9901", 3, 2),
        Model("Plus", "20GBD9901", 4, 2, 4),
        Model("Neo", "20GBJ9901", 4, 2),
    )
}
# Every revision of a model shares the start of its id.
_MODEL_PREFIXES = {m.elgato[:5]: m.name for m in MODELS.values()} | {"20GAA": "Standard"}


@dataclass(slots=True)
class Look:
    """What the user chose for one state of a key."""

    title: str = ""
    show_title: bool = True
    alignment: str = "bottom"
    colour: str = "#ffffff"
    image: tuple[str, bytes] | None = None  # extension, content


@dataclass(slots=True)
class Key:
    uuid: str
    settings: Json
    name: str = ""
    plugin: str = ""
    plugin_name: str = ""
    plugin_version: str = ""
    state: int = 0
    looks: list[Look] = field(default_factory=list)


@dataclass(slots=True)
class Page:
    name: str = ""
    keys: dict[tuple[int, int], Key] = field(default_factory=dict)  # (column, row)
    dials: dict[int, Key] = field(default_factory=dict)

    @property
    def blank(self) -> bool:
        """Only there to keep the numbers of the pages after it."""
        return not (self.name or self.keys or self.dials)


@dataclass(slots=True)
class Profile:
    name: str
    model: str | None
    pages: list[Page]
    skipped: Counter[str] = field(default_factory=Counter)  # reason -> number of keys

    @property
    def numbers(self) -> list[int]:
        """Pages that can be chosen. Page N of the “Blender” profile belongs to a mode."""
        return [n for n, page in enumerate(self.pages) if not page.blank]

    @property
    def key_count(self) -> int:
        return sum(len(p.keys) + len(p.dials) for p in self.pages)


def describe_skipped(skipped: Counter[str]) -> list[str]:
    return [f"{n} key{'s' if n > 1 else ''} left out: {why}" for why, n in skipped.items()]


# --------------------------------------------------------------------------- OpenDeck: read


def opendeck_profiles(config: Path, device: str) -> dict[str, int]:
    """Profiles of a device and their number of pages; the one shown on the deck is first."""
    folder = config / "profiles" / device
    found: dict[str, int] = {}
    if folder.is_dir():
        for entry in sorted(folder.iterdir()):
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                pages = len(list(entry.glob("*.json")))
                if pages:
                    found[f"{entry.name}/"] = pages
            elif entry.suffix == ".json":
                found[entry.stem] = 1
    shown = _selected_opendeck(config, device)
    if shown in found:
        found = {shown: found[shown]} | found
    return found


def _selected_opendeck(config: Path, device: str) -> str:
    try:
        selected = str(_load(config / "profiles" / f"{device}.json").get("selected_profile", ""))
    except ProfileError:
        return ""
    folder, slash, _ = selected.partition("/")
    return f"{folder}/" if slash else selected


def read_opendeck(config: Path, device: str, name: str, model: str | None) -> Profile:
    """Current state of a profile. `name` ends with `/` for a folder of pages.

    OpenDeck writes a key as soon as it is edited, and the settings changed by plugins
    shortly after, so the files are up to date even while it is running.
    """
    base = config / "profiles" / device
    if name.endswith("/"):
        pages = _numbered(list((base / name).glob("*.json")))
    else:
        pages = [(0, "", base / f"{name}.json")]
    if not pages:
        raise ProfileError(f"No page in {base / name}")
    profile = Profile(name.rstrip("/"), model, [])
    grid = MODELS.get(model or "")
    if grid is None:
        raise ProfileError("Unknown Stream Deck model: the profile cannot be exported")
    plugins: dict[str, Json] = {}
    for number, title, file in pages:
        # The plugin asks for pages by position: a missing number stays an empty page.
        while len(profile.pages) < min(number, _MAX_PAGES):
            profile.pages.append(Page())
        images = config / "images" / device / file.relative_to(base).with_suffix("")
        profile.pages.append(
            _opendeck_page(_load(file), title, grid, images, config, plugins, profile.skipped)
        )
    return profile


def _opendeck_page(
    content: Json,
    title: str,
    grid: Model,
    images: Path,
    config: Path | None,
    plugins: dict[str, Json],
    skipped: Counter[str],
    for_opendeck: bool = False,
) -> Page:
    page = Page(title)
    for index, raw in enumerate(_slots(content, "keys")[: grid.keys]):
        key = _opendeck_key(raw, images, config, plugins, skipped, for_opendeck)
        if key:
            page.keys[index % grid.columns, index // grid.columns] = key
    for index, raw in enumerate(_slots(content, "sliders")[: grid.dials]):
        key = _opendeck_key(raw, images, config, plugins, skipped, for_opendeck)
        if key:
            page.dials[index] = key
    return page


def _slots(content: Json, kind: str) -> list[Any]:
    value = content.get(kind)
    return value if isinstance(value, list) else []


def holds_opendeck_pages(file: Path) -> bool:
    """A zip of pages as OpenDeck keeps them (the website's download for OpenDeck, or a
    profile folder zipped by hand), and not a `.streamDeckProfile`."""
    try:
        with zipfile.ZipFile(file) as archive:
            names = [n.replace("\\", "/").lower() for n in archive.namelist()]
    except (zipfile.BadZipFile, OSError):
        return False
    return not any(n.endswith(".sdprofile/manifest.json") for n in names) and any(
        n.endswith(".json") for n in names
    )


def export_opendeck(config: Path, device: str, name: str, target: Path) -> tuple[int, int]:
    """Zip a profile as OpenDeck keeps it, for another OpenDeck: (pages, keys) written.

    `name` ends with `/` for a folder of pages. The pages are copied as they are, so the keys
    of every plugin stay. An icon chosen by the user is a file outside the page: it goes in
    the page as a data: URL, which `read_opendeck_archive` reads back.
    """
    base = config / "profiles" / device
    if name.endswith("/"):
        pages = sorted((base / name).glob("*.json"))
    else:
        pages = [base / f"{name}.json"]
    if not pages:
        raise ProfileError(f"No page in {base / name}")
    files: dict[str, bytes] = {}
    keys = 0
    for file in pages[:_MAX_PAGES]:
        content = _load(file)
        images = config / "images" / device / file.relative_to(base).with_suffix("")
        for raw in (*_slots(content, "keys"), *_slots(content, "sliders")):
            if not isinstance(raw, dict):
                continue
            keys += 1
            for state in raw.get("states") or []:
                chosen = state.get("image_override")
                if chosen and not str(chosen).startswith("data:"):
                    image = _opendeck_image(str(chosen), images / str(raw.get("context")), config)
                    state["image_override"] = _data_url(*image) if image else None
        files[file.relative_to(base).as_posix()] = json.dumps(
            content, ensure_ascii=False, indent=2
        ).encode()
    _write_archive(target, files)
    return len(files), keys


def _data_url(extension: str, content: bytes) -> str:
    kind = {"svg": "svg+xml", "jpg": "jpeg"}.get(extension.lower(), extension.lower())
    return f"data:image/{kind};base64,{base64.b64encode(content).decode()}"


def read_opendeck_archive(
    file: Path, config: Path | None = None, for_opendeck: bool = False
) -> Profile:
    """Read a zip of OpenDeck pages: `<profile>/<N name>.json`, or the pages alone.

    The file says nothing of the Stream Deck it was made for: the model is the one whose
    number of keys and dials matches. `config` is OpenDeck's folder when it is installed, for
    the names of the plugins. Nothing is read outside the archive: an icon is kept only when
    the page holds it, as a data: URL. `for_opendeck` keeps the keys that only exist in
    OpenDeck, for pages that go back to it.
    """
    try:
        with zipfile.ZipFile(file) as archive:
            return _read_opendeck_archive(archive, file.stem, config, for_opendeck)
    except (zipfile.BadZipFile, OSError, NotImplementedError, RuntimeError) as exc:
        raise ProfileError(f"Not a readable zip of OpenDeck pages: {file.name} ({exc})") from exc


def _read_opendeck_archive(
    archive: zipfile.ZipFile, fallback: str, config: Path | None, for_opendeck: bool = False
) -> Profile:
    entries = {
        PurePosixPath(n.replace("\\", "/")): n
        for n in archive.namelist()
        if n.lower().endswith(".json") and not n.endswith("/")
    }
    # A Mac zip also holds `__MACOSX/._<name>` files, which are not pages.
    entries = {
        path: n
        for path, n in entries.items()
        if "__MACOSX" not in path.parts
        and not path.name.startswith(".")
        and path != PurePosixPath(INFO_FILE)
    }
    if not entries:
        raise ProfileError("No OpenDeck page in this zip")
    depth = min(len(path.parts) for path in entries)
    folders = {path.parent for path in entries if len(path.parts) == depth}
    if len(folders) > 1:
        raise ProfileError("Several profiles in this zip: zip the folder of one profile only")
    folder = folders.pop()
    files = [path for path in entries if path.parent == folder][:_MAX_PAGES]
    contents: list[tuple[int, str, Json]] = []
    for number, title, path in _numbered(files):
        if archive.getinfo(entries[path]).file_size > _MAX_FILE:
            raise ProfileError(f"File too large in the zip: {path}")
        content = _parse(archive.read(entries[path]), str(path))
        if not isinstance(content.get("keys"), list):
            raise ProfileError(f"Not an OpenDeck page: {path}")
        contents.append((number, title, content))
    keys = max(len(_slots(c, "keys")) for _, _, c in contents)
    dials = max(len(_slots(c, "sliders")) for _, _, c in contents)
    grid = next((m for m in MODELS.values() if (m.keys, m.dials) == (keys, dials)), None)
    if grid is None:
        raise ProfileError(f"No Stream Deck model has {keys} keys and {dials} dials")
    single = len(files) == 1 and not re.match(r"\d", files[0].stem)
    name = folder.name or (files[0].stem if single else fallback.removesuffix(ARCHIVE_SUFFIX))
    profile = Profile(_file_name(name) or "Profile", grid.name, [])
    plugins: dict[str, Json] = {}
    for number, title, content in contents:
        while len(profile.pages) < min(number, _MAX_PAGES):
            profile.pages.append(Page())
        for raw in (*_slots(content, "keys"), *_slots(content, "sliders")):
            for state in (raw.get("states") or []) if isinstance(raw, dict) else []:
                chosen = state.get("image_override")
                if chosen and not str(chosen).startswith("data:"):
                    state["image_override"] = None  # a path of the author's computer
        profile.pages.append(
            _opendeck_page(
                content, title, grid, Path(), config, plugins, profile.skipped, for_opendeck
            )
        )
    return profile


def _numbered(files: list[_P]) -> list[tuple[int, str, _P]]:
    """Pages of a folder: `<N> <name>` by number, otherwise by name if a file has no number."""
    parsed = [(re.fullmatch(r"(\d{1,4})(?:[ _-]+(.*))?", f.stem), f) for f in files]
    numbers = [int(m[1]) for m, _ in parsed if m]
    if len(numbers) == len(set(numbers)) == len(files):
        return sorted((int(m[1]), m[2] or "", f) for m, f in parsed if m)
    return [(n, f.stem, f) for n, f in enumerate(sorted(files))]


def _renamed(uuid: str) -> str:
    """A page saved before the plugin was renamed: its identifiers, with the name of today."""
    for old in OLD_PLUGIN_UUIDS:
        if uuid == old or uuid.startswith(f"{old}."):
            return _PLUGIN + uuid.removeprefix(old)
    return uuid


def _opendeck_key(
    raw: Json | None,
    images: Path,
    config: Path | None,
    plugins: dict[str, Json],
    skipped: Counter[str],
    for_opendeck: bool = False,
) -> Key | None:
    if not raw:
        return None
    action = raw["action"]
    plugin = _renamed(str(action.get("plugin", "")).removesuffix(".sdPlugin"))
    if plugin in _OPENDECK_ONLY and not for_opendeck:
        skipped[f"“{action.get('name')}” only exists in OpenDeck"] += 1
        return None
    if plugin not in plugins:
        plugins[plugin] = {}
        if config is not None:
            with contextlib.suppress(ProfileError):
                plugins[plugin] = _load(config / "plugins" / f"{plugin}.sdPlugin" / "manifest.json")
    looks = []
    for state in raw.get("states") or []:
        image = None
        chosen = state.get("image_override")
        if chosen:
            image = _opendeck_image(str(chosen), images / str(raw.get("context")), config)
        looks.append(
            Look(
                title=state.get("text_override") or "",
                show_title=bool(state.get("show", True)),
                alignment=str(state.get("alignment") or "bottom"),
                colour=str(state.get("colour") or "#ffffff").lower(),
                image=image,
            )
        )
    return Key(
        uuid=_renamed(str(action["uuid"])),
        settings=raw.get("settings") or {},
        name=str(action.get("name", "")),
        plugin=plugin,
        plugin_name=str(plugins[plugin].get("Name", plugin)),
        plugin_version=str(plugins[plugin].get("Version", "")),
        state=int(raw.get("current_state") or 0),
        looks=looks,
    )


def _opendeck_image(value: str, folder: Path, config: Path | None) -> tuple[str, bytes] | None:
    """`0-user.png` in the key's folder, a path in OpenDeck's folder, or a data: URL."""
    if value.startswith("data:"):
        head, _, data = value.partition(",")
        kind = re.match(r"data:image/(\w+)", head)
        if not kind or ";base64" not in head:
            return None
        try:
            return kind[1], base64.b64decode(data)
        except ValueError:
            return None
    if config is None:
        return None
    path = (folder if value[:1].isdigit() else config) / value
    try:
        return path.suffix.lstrip(".") or "png", path.read_bytes()
    except OSError:
        return None  # the key keeps the icon of its plugin


# --------------------------------------------------------------------------- Elgato: write


def write_elgato(profile: Profile, target: Path) -> None:
    """Write a `.streamDeckProfile` that the Elgato app installs when it is opened."""
    if profile.model is None:
        raise ProfileError("Unknown Stream Deck model")
    model = MODELS[profile.model].elgato
    root = f"Profiles/{_new_id()}.sdProfile"
    default, ids = _new_id(), [_new_id() for _ in profile.pages]
    files: dict[str, bytes] = {
        f"{root}/manifest.json": _dump(
            {
                "Device": {"Model": model},
                "Name": profile.name,
                "Pages": {
                    "Current": "00000000-0000-0000-0000-000000000000",
                    "Default": default.lower(),
                    "Pages": [i.lower() for i in ids],
                },
                "Version": "3.0",
            }
        ),
        f"{root}/Profiles/{default}/manifest.json": _dump(_elgato_page(Page(), {}, "")),
    }
    for page_id, page in zip(ids, profile.pages, strict=True):
        folder = f"{root}/Profiles/{page_id}"
        files[f"{folder}/manifest.json"] = _dump(_elgato_page(page, files, folder))
    used = {k.plugin for p in profile.pages for k in (*p.keys.values(), *p.dials.values())}
    _write_archive(target, {"package.json": _dump(_package(model, sorted(used))), **files})


def _elgato_page(page: Page, files: dict[str, bytes], folder: str) -> Json:
    def actions(keys: dict[str, Key]) -> Json | None:
        return {at: _elgato_action(key, files, folder) for at, key in keys.items()} or None

    controllers: list[Json] = []
    if page.dials:
        dials = {f"{i},0": k for i, k in page.dials.items()}
        controllers.append({"Actions": actions(dials), "Type": "Encoder"})
    keys = {f"{c},{r}": k for (c, r), k in page.keys.items()}
    controllers.append({"Actions": actions(keys), "Type": "Keypad"})
    return {"Controllers": controllers, "Icon": "", "Name": page.name}


def _elgato_action(key: Key, files: dict[str, bytes], folder: str) -> Json:
    states = []
    for look in key.looks or [Look()]:
        state: Json = {
            "FontFamily": "", "FontSize": 12, "FontStyle": "", "FontUnderline": False,
            "OutlineThickness": 2, "ShowTitle": look.show_title,
            "TitleAlignment": look.alignment, "TitleColor": look.colour,
        }
        if look.title:
            state["Title"] = look.title
        if look.image:
            extension, content = look.image
            state["Image"] = f"Images/{uuid.uuid4().hex.upper()}.{extension}"
            files[f"{folder}/{state['Image']}"] = content
        states.append(state)
    return {
        "ActionID": str(uuid.uuid4()),
        "LinkedTitle": True,
        "Name": key.name,
        "Plugin": {"Name": key.plugin_name, "UUID": key.plugin, "Version": key.plugin_version},
        "Resources": None,
        "Settings": key.settings,
        "State": key.state,
        "States": states,
        "UUID": key.uuid,
    }


def _package(model: str, plugins: list[str]) -> Json:
    return {
        "AppVersion": "6.5.0", "DeviceModel": model, "DeviceSettings": None, "FormatVersion": 1,
        "OSType": "Windows", "OSVersion": "10.0", "RequiredPlugins": plugins,
    }


def _write_archive(target: Path, files: dict[str, bytes]) -> None:
    """All or nothing: a failed export leaves the previous file."""
    handle, name = tempfile.mkstemp(prefix=".bcb-", dir=target.parent)
    staging = Path(name)
    try:
        with os.fdopen(handle, "wb") as stream, zipfile.ZipFile(
            stream, "w", zipfile.ZIP_DEFLATED
        ) as archive:
            for path, content in files.items():
                archive.writestr(path, content)
        staging.chmod(0o644)  # mkstemp gives 0600
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)


# --------------------------------------------------------------------------- Elgato: the app


def elgato_profiles(app: Path) -> dict[str, tuple[str, str | None]]:
    """Profiles of the Elgato app: folder -> (name, model). `app`: the app's data folder."""
    for version in ("ProfilesV3", "ProfilesV2"):  # Stream Deck 7, then 6
        found: dict[str, tuple[str, str | None]] = {}
        for folder in sorted((app / version).glob("*.sdProfile")):
            try:
                manifest = _load(folder / "manifest.json")
            except ProfileError:
                continue
            found[f"{version}/{folder.name}"] = (_text(manifest.get("Name")), _model(manifest))
        if found:
            return dict(sorted(found.items(), key=lambda item: item[1][0].lower()))
    return {}


def export_elgato(app: Path, folder: str, target: Path) -> None:
    """Pack a profile of the Elgato app exactly as it is now, icons included."""
    source = app / folder
    manifest = _load(source / "manifest.json")
    files: dict[str, bytes] = {}
    for path in sorted(source.rglob("*")):
        if path.is_file():
            inside = path.relative_to(source).as_posix()
            files[f"Profiles/{source.name}/{inside}"] = path.read_bytes()
    device = manifest.get("Device")
    model = _text(device.get("Model")) if isinstance(device, dict) else ""
    plugins: set[str] = set()
    for path in source.glob("Profiles/*/manifest.json"):
        for _, _, raw in _elgato_actions(_load(path)):
            plugins.add(_plugin_of(raw))
    package = _package(model, sorted(plugins - {""}))
    _write_archive(target, {"package.json": _dump(package), **files})


# --------------------------------------------------------------------------- Elgato: read


def read_elgato(file: Path) -> Profile:
    """Read a `.streamDeckProfile`, exported by the app or by this add-on."""
    try:
        with zipfile.ZipFile(file) as archive:
            return _read_archive(archive)
    except (zipfile.BadZipFile, OSError, NotImplementedError, RuntimeError) as exc:
        raise ProfileError(f"Not a readable Stream Deck profile: {file.name} ({exc})") from exc


def _read_archive(archive: zipfile.ZipFile) -> Profile:
    names = {n.replace("\\", "/").lower(): n for n in archive.namelist()}

    def read(path: str) -> bytes | None:
        name = names.get(path.lower())
        if name is None:
            return None
        if archive.getinfo(name).file_size > _MAX_FILE:
            raise ProfileError(f"File too large in the profile: {path}")
        return archive.read(name)

    roots = [n for n in names if re.fullmatch(r"(?:.*/)?[^/]+\.sdprofile/manifest\.json", n)]
    if not roots:
        raise ProfileError("This file is not a Stream Deck profile")
    manifest_path = min(roots, key=lambda n: n.count("/"))
    root = manifest_path.removesuffix("/manifest.json")
    manifest = _parse(read(manifest_path), manifest_path)
    pages = manifest.get("Pages")
    if not isinstance(pages, dict):
        raise ProfileError("Profile of an old Stream Deck app: export it again with version 6.5+")
    profile = Profile(_text(manifest.get("Name")) or "Stream Deck", _model(manifest), [])
    if profile.name == f"{_FOLLOWED_PROFILE} {profile.model}":
        profile.name = _FOLLOWED_PROFILE  # the plugin's own profile is named after the model

    listed = [str(i) for i in pages.get("Pages") or []][:_MAX_PAGES]
    default = str(pages.get("Default") or "")
    for page_id in (*listed, *([default] if default and default not in listed else [])):
        folder = next(
            (
                f"{root}/profiles/{i}"
                for i in _page_folders(page_id)
                if f"{root}/profiles/{i}/manifest.json".lower() in names
            ),
            None,
        )
        if folder is None:
            if page_id != default:
                raise ProfileError(f"Incomplete profile: page {page_id} is missing")
            continue
        content = _parse(read(f"{folder}/manifest.json"), folder)
        page = Page(_text(content.get("Name")))
        for kind, at, raw in _elgato_actions(content):
            key = _elgato_key(raw, folder, read)
            if kind == "Encoder":
                page.dials[at[0]] = key
            elif kind == "Keypad":
                page.keys[at] = key
        # The default page is an extra one, almost always empty.
        if page_id in listed or page.keys or page.dials:
            profile.pages.append(page)
    return profile


def _page_folders(page_id: str) -> tuple[str, ...]:
    """Folder names of a page: its id, or the id in the base 32 of Stream Deck 6."""
    try:
        packed = base64.b32hexencode(uuid.UUID(page_id).bytes).decode().rstrip("=")
    except ValueError:
        raise ProfileError("Unreadable page list in the profile") from None
    return page_id, packed.replace("V", "W").replace("U", "V") + "Z"


def _elgato_actions(page: Json) -> Iterator[tuple[str, tuple[int, int], Json]]:
    for controller in page.get("Controllers") or []:
        for at, raw in (controller.get("Actions") or {}).items():
            position = re.fullmatch(r"(\d{1,2}),(\d{1,2})", at)
            if position and isinstance(raw, dict) and raw.get("UUID"):
                yield str(controller.get("Type")), (int(position[1]), int(position[2])), raw


def _plugin_of(raw: Json) -> str:
    plugin = raw.get("Plugin")
    return _renamed(_text(plugin.get("UUID"))) if isinstance(plugin, dict) else ""


def _elgato_key(raw: Json, folder: str, read: Callable[[str], bytes | None]) -> Key:
    looks = []
    for state in raw.get("States") or []:
        image = None
        path = PurePosixPath(_text(state.get("Image")).replace("\\", "/"))
        if path.name:
            content = read(f"{folder}/Images/{path.name}")
            extension = path.suffix.lstrip(".").lower()
            if content and extension in ("png", "svg", "jpg", "jpeg", "gif", "webp", "bmp"):
                image = (extension, content)
        looks.append(
            Look(
                title=_text(state.get("Title")),
                show_title=state.get("ShowTitle") is not False,
                alignment=_text(state.get("TitleAlignment")),
                colour=_text(state.get("TitleColor")),
                image=image,
            )
        )
    settings = raw.get("Settings")
    state = raw.get("State")
    plugin = raw.get("Plugin")
    plugin = plugin if isinstance(plugin, dict) else {}
    return Key(
        uuid=_renamed(str(raw["UUID"])),
        settings=settings if isinstance(settings, dict) else {},
        name=_text(raw.get("Name")),
        plugin=_plugin_of(raw),
        plugin_name=_text(plugin.get("Name")),
        plugin_version=_text(plugin.get("Version")),
        state=state if isinstance(state, int) else 0,
        looks=looks,
    )


def _model(manifest: Json) -> str | None:
    device = manifest.get("Device")
    model = _text(device.get("Model")) if isinstance(device, dict) else ""
    return _MODEL_PREFIXES.get(model[:5])


# --------------------------------------------------------------------------- OpenDeck: write


@dataclass(frozen=True, slots=True)
class Installed:
    name: str  # may differ from the one asked for: nothing is overwritten by default
    pages: int
    keys: int
    skipped: Counter[str]
    replaced: Path | None  # where the previous pages were moved


def opendeck_name(profile: Profile, name: str = "") -> str:
    """Name of the profile in OpenDeck: the one typed, otherwise its own."""
    return _file_name(name or profile.name) or "Stream Deck"


def opendeck_has(config: Path, device: str, name: str) -> bool:
    base = config / "profiles" / device
    return (base / name).exists() or (base / f"{name}.json").exists()


def install_opendeck(
    profile: Profile,
    config: Path,
    device: str,
    model: str,
    name: str = "",
    numbers: Collection[int] | None = None,
    into_existing: bool = False,
) -> Installed:
    """Write the pages `numbers` (default: all) in OpenDeck's folder, for this device.

    Pages keep their numbers. A profile of the same name is kept and the new one gets another
    name, unless `into_existing`: the pages then take the place of those with the same numbers,
    which are moved aside, and the other pages stay. OpenDeck must be stopped for that, it
    holds its pages in memory and would write them back.
    """
    grid = MODELS[model]
    actions = _installed_actions(config / "plugins")
    base = config / "profiles" / device
    wanted = final = opendeck_name(profile, name)
    suffix = 2
    while not into_existing and opendeck_has(config, device, final):
        final = f"{wanted} {suffix}"
        suffix += 1
    # Page number -> name of its file today.
    current = {n: f.stem for n, _, f in _numbered(list((base / final).glob("*.json")))}
    chosen = [n for n in profile.numbers if numbers is None or n in numbers]
    if not chosen:
        raise ProfileError("No page chosen")

    skipped = Counter(profile.skipped)
    count = 0
    base.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".bcb-profile-", dir=config))
    try:
        pages, images = staging / "pages", staging / "images"
        pages.mkdir()
        images.mkdir()
        # Always a folder: OpenDeck lists it as a group, and the plugin finds page N by number.
        for number in chosen:
            page = profile.pages[number]
            stem = current.get(number) or f"{number} {_file_name(page.name)}".strip()
            content, placed = _opendeck_content(page, grid, actions, skipped, images / stem)
            count += placed
            (pages / f"{stem}.json").write_text(
                json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        if count == 0:
            raise ProfileError(
                "No key of this profile can be used in OpenDeck: "
                + ("; ".join(describe_skipped(skipped)) or "it is empty")
            )
        replaced = None
        image_target = config / "images" / device / final
        for page_file in pages.iterdir():
            moved = _move_aside(config, device, final, page_file.stem, replaced)
            replaced = moved or replaced
            # Icons first: OpenDeck never sees a page without them.
            if (images / page_file.stem).is_dir():
                image_target.mkdir(parents=True, exist_ok=True)
                (images / page_file.stem).rename(image_target / page_file.stem)
            (base / final).mkdir(exist_ok=True)
            page_file.rename(base / final / page_file.name)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return Installed(final, len(chosen), count, skipped, replaced)


def write_opendeck_archive(profile: Profile, target: Path, plugins: Path) -> Counter[str]:
    """Write the pages as a zip that `read_opendeck_archive` reads: `<profile>/<N name>.json`.

    `plugins` is the folder of the installed plugins, of OpenDeck or of the Elgato app: a key
    is saved as OpenDeck would from their manifests. Icons chosen by the user go in the pages,
    as data: URLs. Returns the keys left out here, by reason.
    """
    grid = MODELS.get(profile.model or "")
    if grid is None:
        raise ProfileError("Unknown Stream Deck model")
    actions = _installed_actions(plugins)
    skipped: Counter[str] = Counter()
    folder = _file_name(profile.name) or "Profile"
    files: dict[str, bytes] = {}
    count = 0
    for number in profile.numbers:
        page = profile.pages[number]
        content, placed = _opendeck_content(page, grid, actions, skipped, None)
        count += placed
        stem = f"{number} {_file_name(page.name)}".strip()
        files[f"{folder}/{stem}.json"] = json.dumps(content, ensure_ascii=False, indent=2).encode()
    if count == 0:
        raise ProfileError(
            "No key of these pages can be used in OpenDeck: "
            + ("; ".join(describe_skipped(skipped)) or "they are empty")
        )
    _write_archive(target, files)
    return skipped


def _opendeck_content(
    page: Page, grid: Model, actions: dict[str, Json], skipped: Counter[str], images: Path | None
) -> tuple[Json, int]:
    """A page as OpenDeck keeps it, and the number of its keys. Icons chosen by the user are
    written in `images`, or kept in the page as data: URLs without it."""
    slots: dict[str, list[Json | None]] = {
        "Keypad": [None] * grid.keys,
        "Encoder": [None] * grid.dials,
    }
    placed = [
        *(("Keypad", r * grid.columns + c, c < grid.columns and r < grid.rows, k)
          for (c, r), k in page.keys.items()),
        *(("Encoder", i, i < grid.dials, k) for i, k in page.dials.items()),
    ]
    count = 0
    for kind, index, fits, key in placed:
        if not fits:
            skipped[f"no such place on a Stream Deck {grid.name}"] += 1
            continue
        key = _for_opendeck(key)
        action = actions.get(key.uuid.lower())
        if action is None:
            skipped[_why_missing(key)] += 1
            continue
        slots[kind][index] = _opendeck_instance(key, action, f"{kind}.{index}.0", images)
        count += 1
    return {"infobars": [], "keys": slots["Keypad"], "sliders": slots["Encoder"]}, count


def _move_aside(
    config: Path, device: str, name: str, page: str, backup: Path | None
) -> Path | None:
    """Previous page and its icons, moved to `bananadeck-replaced-<date>/`."""
    for path in (
        config / "profiles" / device / name / f"{page}.json",
        config / "images" / device / name / page,  # also left by a page deleted earlier
    ):
        if path.exists():
            backup = backup or config / f"bananadeck-replaced-{time.strftime('%Y%m%d-%H%M%S')}"
            target = backup / path.relative_to(config)
            target.parent.mkdir(parents=True, exist_ok=True)
            path.replace(target)
    return backup


def _why_missing(key: Key) -> str:
    if key.uuid.startswith(_ELGATO_ONLY):
        return f"“{key.name or key.uuid}” only exists in the Elgato app"
    return f"plugin not installed in OpenDeck ({key.plugin or key.uuid})"


def _installed_actions(plugins: Path) -> dict[str, Json]:
    """Actions of the installed plugins, as OpenDeck saves them in a key."""
    actions: dict[str, Json] = {}
    for folder in sorted(plugins.glob("*.sdPlugin")):
        try:
            manifest = _load(folder / "manifest.json")
        except ProfileError:
            continue
        for action in manifest.get("Actions") or []:
            try:
                actions[str(action["UUID"]).lower()] = _opendeck_action(action, manifest, folder)
            except (KeyError, TypeError, AttributeError):
                continue  # OpenDeck would not load it either
    return actions


def _opendeck_action(action: Json, manifest: Json, folder: Path) -> Json:
    def icon(path: str) -> str:
        # Same order as OpenDeck (`convert_icon`).
        for suffix in (".svg", "@2x.png"):
            if (folder / f"{path}{suffix}").is_file():
                return f"plugins/{folder.name}/{path}{suffix}"
        return f"plugins/{folder.name}/{path}.png"

    inspector = action.get("PropertyInspectorPath") or manifest.get("PropertyInspectorPath")
    action_icon = icon(str(action.get("Icon", "")))
    return {
        "controllers": action.get("Controllers") or ["Keypad"],
        "disable_automatic_states": bool(action.get("DisableAutomaticStates", False)),
        "encoder": None,  # OpenDeck fills it from the plugin
        "icon": action_icon,
        "name": str(action["Name"]),
        "plugin": folder.name,
        "property_inspector": f"plugins/{folder.name}/{inspector}" if inspector else "",
        "states": [
            {
                "alignment": state.get("TitleAlignment") or "middle",
                "background_colour": "#000000",
                "colour": state.get("TitleColor") or "#FFFFFF",
                "family": "Liberation Sans",
                "image": icon(str(state["Image"])) if state.get("Image") else action_icon,
                "image_override": None,
                "image_scale": 100,
                "name": state.get("Name") or "",
                "show": state.get("ShowTitle") is not False,
                "size": 16,
                "stroke_colour": "#000000",
                "stroke_size": 3,
                "style": "Regular",
                "text": state.get("Title") or "",
                "text_override": None,
                "underline": False,
            }
            for state in action["States"]
        ],
        "supported_in_multi_actions": action.get("SupportedInMultiActions") is not False,
        "tooltip": action.get("Tooltip") or "",
        "uuid": str(action["UUID"]),
        "visible_in_action_list": action.get("VisibleInActionsList") is not False,
    }


def _opendeck_instance(key: Key, action: Json, context: str, images: Path | None) -> Json:
    states = [dict(state) for state in action["states"]]
    for index, (state, look) in enumerate(zip(states, key.looks, strict=False)):
        state["show"] = look.show_title
        state["text_override"] = look.title or None
        if look.alignment in ("top", "middle", "bottom"):
            state["alignment"] = look.alignment
        if re.fullmatch(r"#[0-9a-fA-F]{6}", look.colour):
            state["colour"] = look.colour
        if look.image and images is None:
            state["image_override"] = _data_url(*look.image)
        elif look.image:
            extension, content = look.image
            file = images / context / f"{index}-user.{extension}"
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
            state["image_override"] = file.name
    return {
        "action": action,
        "children": None,
        "context": context,
        "current_state": key.state if 0 <= key.state < len(states) else 0,
        "settings": key.settings,
        "states": states,
    }


# --------------------------------------------------------------------------- hotkeys

_NUMPAD = 16384  # in `KeyModifiers`
_DIGITS = ("ZERO", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE")
_NUMPAD_KEYS = {
    **{ord(str(n)): f"NUMPAD_{n}" for n in range(10)},
    ord("+"): "NUMPAD_PLUS", ord("-"): "NUMPAD_MINUS", ord("*"): "NUMPAD_ASTERIX",
    ord("/"): "NUMPAD_SLASH", ord("."): "NUMPAD_PERIOD", 0x01000005: "NUMPAD_ENTER",
}
# Qt key codes: the same on Windows and macOS, unlike `VKeyCode`.
_KEYS = {
    **{code: chr(code) for code in range(ord("A"), ord("Z") + 1)},
    **{ord(str(n)): name for n, name in enumerate(_DIGITS)},
    **{0x01000030 + n: f"F{n + 1}" for n in range(24)},
    ord(" "): "SPACE", ord("-"): "MINUS", ord("="): "EQUAL", ord("."): "PERIOD",
    ord(","): "COMMA", ord("/"): "SLASH", ord("`"): "ACCENT_GRAVE", ord(";"): "SEMI_COLON",
    ord("'"): "QUOTE", ord("["): "LEFT_BRACKET", ord("]"): "RIGHT_BRACKET",
    ord("\\"): "BACK_SLASH",
    0x01000000: "ESC", 0x01000001: "TAB", 0x01000003: "BACK_SPACE", 0x01000004: "RET",
    0x01000005: "NUMPAD_ENTER", 0x01000007: "DEL", 0x01000010: "HOME", 0x01000011: "END",
    0x01000012: "LEFT_ARROW", 0x01000013: "UP_ARROW",
    0x01000014: "RIGHT_ARROW", 0x01000015: "DOWN_ARROW", 0x01000016: "PAGE_UP",
    0x01000017: "PAGE_DOWN",
}


def _for_opendeck(key: Key) -> Key:
    """The Elgato app's own Hotkey becomes a Shortcut of the plugin; other keys are unchanged."""
    if key.uuid != _HOTKEY:
        return key
    hotkeys = key.settings.get("Hotkeys")
    first = hotkeys[0] if isinstance(hotkeys, list) and hotkeys else None
    if not isinstance(first, dict):
        return key
    bits = first.get("KeyModifiers")
    bits = bits if isinstance(bits, int) else 0
    held = {
        "shift": bool(first.get("KeyShift", bits & 1)),
        "ctrl": bool(first.get("KeyCtrl", bits & 2)),
        "alt": bool(first.get("KeyOption", bits & 4)),
        "oskey": bool(first.get("KeyCmd", bits & 8)),
    }
    code = first.get("QTKeyCode")
    code = code if isinstance(code, int) else -1
    main = (_NUMPAD_KEYS.get(code) if bits & _NUMPAD else None) or _KEYS.get(code)
    settings: Json = {"via": "clavier", "key": main, **held}  # “clavier”: real keystroke
    if main is None:
        modifiers = [name for name, on in held.items() if on]
        if len(modifiers) != 1:
            return key
        # A modifier alone is held down with the key.
        only = modifiers[0]
        name = "OSKEY" if only == "oskey" else f"LEFT_{only.upper()}"
        settings |= {"key": name, only: False, "hold": True}
    looks = key.looks[:1]
    if looks and looks[0].title:
        settings["label"] = looks[0].title  # the plugin draws it
        looks = [Look(image=looks[0].image)]
    return Key(_SHORTCUT, settings, "Shortcut", _PLUGIN, looks=looks)


# --------------------------------------------------------------------------- helpers


def _new_id() -> str:
    return str(uuid.uuid4()).upper()


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _dump(content: Json) -> bytes:
    return json.dumps(content, ensure_ascii=False).encode()


def _parse(content: bytes | None, what: str) -> Json:
    try:
        value = json.loads(content or b"")
    except ValueError as exc:
        raise ProfileError(f"Unreadable file: {what}") from exc
    if not isinstance(value, dict):
        raise ProfileError(f"Unreadable file: {what}")
    return value


def _load(path: Path) -> Json:
    try:
        return _parse(path.read_bytes(), str(path))
    except OSError as exc:
        raise ProfileError(f"Unreadable file: {path}") from exc


def _file_name(name: str) -> str:
    """Name usable as a file and as an OpenDeck profile (`/` separates its folders)."""
    return re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", name).strip(" .")[:80]
