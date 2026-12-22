# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which Blender pages each Stream Deck gets. PURE, NEVER imports bpy.

The choice is two settings of the plugin, the same in OpenDeck and in the Elgato app:
- `decks_off`: Stream Decks left alone;
- `pages_off`: for a Stream Deck, the pages it does not get. The plugin never creates nor shows
  them there: when Blender goes to a mode or an editor whose page is left out, the deck keeps the
  page it shows.

Page numbers are the same on every deck (page 2 is Sculpt everywhere), so a page left out never
moves the others.

What differs is where the pages are:
- OpenDeck: files `profiles/<device>/Blender/<N> <name>.json`. Only the chosen pages are copied
  from the plugin (Stream Deck XL; on the other models the plugin writes each chosen page, adapted
  to the model, the first time it is shown). A page taken away is moved to a backup folder when
  OpenDeck is stopped, and only stops being shown otherwise: OpenDeck holds its pages in memory.
- Elgato app: the profile shipped with the plugin holds every page, a plugin cannot change it.
  The choice only decides which pages are shown. Reading and writing the settings goes through
  the running plugin (`plugin_settings` message).
"""

from __future__ import annotations

import shutil
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import opendeck, pages
from .profiles import ProfileError, _move_aside, _numbered

MODE, EDITOR, CUSTOM = "MODE", "EDITOR", "CUSTOM"
# Setting of the plugin: pages also follow the editor under the mouse (default), or only the mode.
FOLLOW_EDITORS = "follow_editors"

Json = dict[str, Any]
PagesOff = dict[str, tuple[int, ...]]


@dataclass(frozen=True, slots=True)
class PageInfo:
    number: int
    name: str
    kind: str  # MODE | EDITOR | CUSTOM (made with “New page”)
    wanted: bool  # shown on this deck
    present: bool  # its file exists (OpenDeck); always true in the Elgato app
    shown_for: tuple[str, ...] = ()  # labels of the modes and editors that show it


@dataclass(frozen=True, slots=True)
class Deck:
    id: str
    label: str
    model: str | None
    on: bool  # gets the Blender pages
    pages: tuple[PageInfo, ...]

    @property
    def wanted(self) -> tuple[PageInfo, ...]:
        return tuple(page for page in self.pages if page.wanted)


@dataclass(frozen=True, slots=True)
class Choice:
    """What the user chose: decks left alone, and pages left out on the others."""

    decks_off: tuple[str, ...] = ()
    pages_off: Mapping[str, tuple[int, ...]] = field(default_factory=dict)

    def settings(self) -> Json:
        """As the plugin stores it."""
        return {
            "decks_off": list(self.decks_off),
            "pages_off": {d: list(off) for d, off in sorted(self.pages_off.items()) if off},
        }


@dataclass(frozen=True, slots=True)
class Applied:
    copied: Mapping[str, int]  # deck -> pages copied from the plugin
    moved: Mapping[str, int]  # deck -> pages moved to the backup folder
    kept: Mapping[str, int]  # deck -> pages left out whose file stays (OpenDeck is running)
    backup: Path | None


def default_pages() -> tuple[tuple[int, str, str], ...]:
    """Pages shipped with the plugin: (number, name, kind), by number."""
    rows = [(n, label, MODE) for _, label, n in pages.MODES]
    rows += [(n, label, EDITOR) for _, label, n in pages.EDITORS]
    return tuple(sorted(rows))


def parse_pages_off(raw: object) -> PagesOff:
    """`pages_off` as read from the settings; what cannot be read is left out."""
    if not isinstance(raw, dict):
        return {}
    found: PagesOff = {}
    for deck, numbers in raw.items():
        if not isinstance(deck, str) or not isinstance(numbers, list):
            continue
        off = sorted({n for n in numbers if type(n) is int and n >= 0})
        if off:
            found[deck] = tuple(off)
    return found


def connections(settings: Mapping[str, object]) -> dict[int, tuple[str, ...]]:
    """Page number -> labels of the modes and editors that show it, from the plugin settings."""
    shown: dict[int, list[str]] = {}
    for group, table in (("modes", pages.MODES), ("editors", pages.EDITORS)):
        chosen = settings.get(group)
        chosen = chosen if isinstance(chosen, dict) else {}
        for key, label, default in table:
            page = chosen.get(key, default)
            if isinstance(page, int) and not isinstance(page, bool):
                shown.setdefault(page, []).append(label)
    return {page: tuple(labels) for page, labels in shown.items()}


def _page_list(
    off: Collection[int],
    shown: Mapping[int, tuple[str, ...]],
    files: Mapping[int, str] | None,
) -> tuple[PageInfo, ...]:
    """`files`: number -> name of the pages on disk (OpenDeck); None in the Elgato app."""
    known = {n: (name, kind) for n, name, kind in default_pages()}
    for number, name in (files or {}).items():
        known.setdefault(number, (name or f"Page {number}", CUSTOM))
    return tuple(
        PageInfo(
            number=number,
            name=name,
            kind=kind,
            wanted=number not in off,
            present=files is None or number in files,
            shown_for=shown.get(number, ()),
        )
        for number, (name, kind) in sorted(known.items())
    )


# --------------------------------------------------------------------------- OpenDeck


def opendeck_decks(
    config: Path,
    plugin_dir_name: str,
    devices: Sequence[str],
    models: Mapping[str, str | None],
    fallback: Choice | None = None,
) -> list[Deck]:
    """Stream Decks known to OpenDeck, with the pages they have and those they get.

    `fallback`: the choice kept by the add-on, used for what the plugin settings do not say yet
    (OpenDeck deletes them when the plugin is uninstalled).
    """
    settings = opendeck.read_settings(config, plugin_dir_name)
    fallback = fallback or Choice()
    decks_off = settings.get("decks_off")
    off_decks = (
        [str(d) for d in decks_off] if isinstance(decks_off, list) else list(fallback.decks_off)
    )
    pages_off = (
        parse_pages_off(settings["pages_off"])
        if "pages_off" in settings
        else dict(fallback.pages_off)
    )
    shown = connections(settings)
    profile = pages.followed_profile(config, plugin_dir_name)
    decks = []
    for device in devices:
        folder = config / "profiles" / device / profile
        files = {n: name for n, name, _ in _numbered(list(folder.glob("*.json")))}
        model = models.get(device)
        decks.append(
            Deck(
                id=device,
                label=f"Stream Deck {model} ({device})" if model else device,
                model=model,
                on=device not in off_decks,
                pages=_page_list(pages_off.get(device, ()), shown, files),
            )
        )
    return decks


def apply_opendeck(
    config: Path,
    plugin_dir_name: str,
    choice: Choice,
    devices: Sequence[str],
    models: Mapping[str, str | None],
    running: bool,
) -> Applied:
    """Save the choice, copy the chosen pages that are missing, take away those left out.

    Nothing existing is overwritten. Pages are only moved away while OpenDeck is stopped.
    """
    profile = pages.followed_profile(config, plugin_dir_name)
    source = config / "plugins" / plugin_dir_name / "profiles" / "opendeck" / "Blender"
    bundled = {n: f for n, _, f in _numbered(list(source.glob("*.json")))}
    copied: dict[str, int] = {}
    moved: dict[str, int] = {}
    kept: dict[str, int] = {}
    backup: Path | None = None
    for device in devices:
        if device in choice.decks_off:
            continue  # left alone: its pages are not touched either
        off = set(choice.pages_off.get(device, ()))
        folder = config / "profiles" / device / profile
        current = {n: f for n, _, f in _numbered(list(folder.glob("*.json")))}
        for number, file in current.items():
            if number not in off:
                continue
            if running:
                kept[device] = kept.get(device, 0) + 1
                continue
            backup = _move_aside(config, device, profile, file.stem, backup)
            moved[device] = moved.get(device, 0) + 1
        # The files are Stream Deck XL pages; the plugin adapts them for the other models.
        if models.get(device) != "XL" or profile != "Blender":
            continue
        for number, file in bundled.items():
            if number in off or number in current:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            staging = folder.parent / f".bcb-{file.name}.new"
            shutil.copy2(file, staging)
            staging.rename(folder / file.name)
            copied[device] = copied.get(device, 0) + 1
    # Last: a page is never asked for before its file is there.
    opendeck.update_settings(config, plugin_dir_name, choice.settings())
    return Applied(copied, moved, kept, backup)


# --------------------------------------------------------------------------- running plugin


def plugin_decks(state: Mapping[str, object]) -> list[Deck]:
    """Stream Decks connected to the running plugin, from its `plugin_settings` answer."""
    settings = state.get("globals")
    settings = settings if isinstance(settings, dict) else {}
    pages_off = parse_pages_off(settings.get("pages_off"))
    shown = connections(tables_to_settings(settings))
    decks = []
    raw = state.get("decks")
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            continue
        device = entry["id"]
        model = entry.get("model") if isinstance(entry.get("model"), str) else None
        name = entry.get("name") if isinstance(entry.get("name"), str) else ""
        label = name or (f"Stream Deck {model}" if model else device)
        decks.append(
            Deck(
                id=device,
                label=label,
                model=model,
                on=entry.get("on") is not False,
                pages=_page_list(pages_off.get(device, ()), shown, None),
            )
        )
    # Two decks of the same name are told apart by their id.
    names = [deck.label for deck in decks]
    return [
        Deck(d.id, f"{d.label} ({d.id[:8]})" if names.count(d.label) > 1 else d.label,
             d.model, d.on, d.pages)
        for d in decks
    ]


def tables_to_settings(settings: Mapping[str, object]) -> Json:
    """Settings as stored, from the answer of the plugin: `modes` and `editors` come as tables
    (`[{mode, page, default}]`, `[{editor, page, default}]`)."""
    stored: Json = {
        name: settings[name]
        for name in ("follow", FOLLOW_EDITORS)
        if isinstance(settings.get(name), bool)
    }
    for group, key in (("modes", "mode"), ("editors", "editor")):
        rows = settings.get(group)
        if isinstance(rows, dict):
            stored[group] = dict(rows)
        elif isinstance(rows, list):
            stored[group] = {
                row[key]: row.get("page")
                for row in rows
                if isinstance(row, dict) and isinstance(row.get(key), str)
            }
    return stored


# --------------------------------------------------------------------------- one page


def choice_of(decks: Sequence[Deck]) -> Choice:
    """The choice in effect, as read."""
    return Choice(
        decks_off=tuple(d.id for d in decks if not d.on),
        pages_off={
            d.id: tuple(p.number for p in d.pages if not p.wanted)
            for d in decks
            if any(not p.wanted for p in d.pages)
        },
    )


def with_page(choice: Choice, deck: str, number: int, wanted: bool) -> Choice:
    """The same choice with one page added to a deck, or taken away."""
    off = set(choice.pages_off.get(deck, ()))
    (off.discard if wanted else off.add)(number)
    pages_off = {d: o for d, o in choice.pages_off.items() if d != deck}
    if off:
        pages_off[deck] = tuple(sorted(off))
    return Choice(choice.decks_off, pages_off)


def connect_page(
    settings: Mapping[str, object],
    number: int,
    modes: Collection[str],
    editors: Collection[str],
) -> Json:
    """`modes` and `editors` settings where the page `number` is shown for exactly these modes
    and editors. One that showed it and is not chosen any more goes back to its own page, or
    shows none if this was its own."""
    changed: Json = {}
    for group, table, chosen in (
        ("modes", pages.MODES, modes),
        ("editors", pages.EDITORS, editors),
    ):
        current = settings.get(group)
        current = dict(current) if isinstance(current, dict) else {}
        for key, _, default in table:
            if key in chosen:
                current[key] = number
            elif current.get(key, default) == number:
                if default == number:
                    current[key] = None
                else:
                    current.pop(key, None)
        changed[group] = current
    return changed


def connected_keys(settings: Mapping[str, object], number: int) -> tuple[set[str], set[str]]:
    """Keys of the modes and of the editors that show the page `number`."""
    found: list[set[str]] = []
    for group, table in (("modes", pages.MODES), ("editors", pages.EDITORS)):
        current = settings.get(group)
        current = current if isinstance(current, dict) else {}
        found.append({key for key, _, default in table if current.get(key, default) == number})
    return found[0], found[1]


def follows_editors(settings: Mapping[str, object]) -> bool:
    """Pages follow the editor under the mouse too, not only the mode."""
    return settings.get(FOLLOW_EDITORS) is not False


def check_reply(reply: Mapping[str, object]) -> Json:
    """Answer of the plugin to `plugin_settings`, or a ProfileError for the user."""
    if reply.get("status") == "ok" and isinstance(reply.get("result"), dict):
        result: Json = dict(reply["result"])  # type: ignore[call-overload]
        return result
    code = reply.get("code")
    if code == 503:
        raise ProfileError(
            "The Stream Deck plugin is not connected: open the Stream Deck app (or OpenDeck) "
            "and check that the bridge is running"
        )
    if code == 504:
        raise ProfileError(
            "The Stream Deck plugin did not answer: update it with “Install everything”"
        )
    raise ProfileError(str(reply.get("error") or "refused by the plugin"))
