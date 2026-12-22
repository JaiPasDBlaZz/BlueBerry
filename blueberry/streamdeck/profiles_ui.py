# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Buttons of the preferences that move a profile between OpenDeck and the Stream Deck app.

The conversion is in profiles.py (no bpy). On Linux the host is OpenDeck, on Windows and macOS
it is the Elgato app: the same two buttons export the profile in use there, and install the one
that comes from the other side. With OpenDeck a third button exports the profile as a zip of
its pages, for another computer with OpenDeck.
"""

from __future__ import annotations

import tempfile
import textwrap
from dataclasses import replace
from pathlib import Path

import bpy

from ..core.logging import get_logger
from . import opendeck, profiles, share
from .deck_add import plugin_transport
from .installer import plan as p
from .installer import run as r
from .installer.ui import environment

log = get_logger(__name__)

_WRAP = 80

# Blender does not keep the strings of a dynamic enum alive: the last lists are held here.
_profile_items: list[tuple[str, str, str]] = []
_deck_items: list[tuple[str, str, str]] = []
# File being installed, between the file window and the choice of the pages; its info when
# the pages were shared (share.py).
_opened: tuple[Path, profiles.Profile, share.Info | None] | None = None
# Profile being shared, between the choice of the pages and the file window.
_sharing: profiles.Profile | None = None
_to_share: tuple[profiles.Profile, share.Info, list[str], bool] | None = None  # …, for OpenDeck
# Lines of a script shown in the install window before “Read the scripts”.
_SCRIPT_PREVIEW = 8
_SEND = "Send the file on the BananaDeck Discord"
# Result of the last export or install, shown under the buttons: (icon, line).
_last: list[tuple[str, str]] = []


def _app_folder(host: p.Host) -> Path | None:
    """Data folder of OpenDeck or of the Elgato app."""
    return host.plugins_dir.parent if host.plugins_dir else None


def _list_profiles(
    _self: bpy.types.Operator, _context: bpy.types.Context | None
) -> list[tuple[str, str, str]]:
    global _profile_items
    host = environment().host
    app = _app_folder(host)
    items: list[tuple[str, str, str]] = []
    if app is not None and host.is_opendeck:
        for device in host.devices:
            for name, pages in profiles.opendeck_profiles(app, device).items():
                count = _count(pages, "page")
                label = f"{name.rstrip('/')} ({count}), {p.deck_label(host, device)}"
                items.append((f"{device}|{name}", label, "Export this profile as it is now"))
    elif app is not None:
        for folder, (name, model) in profiles.elgato_profiles(app).items():
            label = f"{name or folder}, Stream Deck {model}" if model else name or folder
            items.append((folder, label, "Export this profile as it is now"))
    _profile_items = items or [("", "No profile found", "")]
    return _profile_items


def _list_decks(
    _self: bpy.types.Operator, _context: bpy.types.Context | None
) -> list[tuple[str, str, str]]:
    global _deck_items
    host = environment().host
    _deck_items = [(d, p.deck_label(host, d), "") for d in host.devices if host.models.get(d)]
    return _deck_items


def finish(operator: bpy.types.Operator, done: str, notes: list[str]) -> set[str]:
    _last[:] = [("CHECKMARK", done), *(("INFO", note) for note in notes)]
    operator.report({"INFO"}, done)
    return {"FINISHED"}


def fail(operator: bpy.types.Operator, message: str) -> set[str]:
    _last[:] = [("ERROR", message)]
    operator.report({"ERROR"}, message)
    return {"CANCELLED"}


class BCB_OT_export_profile(bpy.types.Operator):
    bl_idname = "bcb.export_profile"
    bl_label = "Export"
    bl_description = (
        "Save a profile as it is now, with your keys, settings and icons, in a "
        ".streamDeckProfile file to install on the other computer"
    )

    profile: bpy.props.EnumProperty(name="Profile", items=_list_profiles)  # type: ignore[valid-type]
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")  # type: ignore[valid-type]
    filter_glob: bpy.props.StringProperty(  # type: ignore[valid-type]
        default=profiles.FILTER_GLOB, options={"HIDDEN"}
    )
    check_existing: bpy.props.BoolProperty(  # type: ignore[valid-type]
        default=True, options={"HIDDEN"}
    )

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        if not self.profile:
            return fail(self, "No profile to export")
        label = next((i[1] for i in _profile_items if i[0] == self.profile), "Profile")
        name = label.split(" (")[0].split(", ")[0]
        self.filepath = str(Path.home() / f"{_safe_name(name)}{profiles.EXTENSION}")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def check(self, _context: bpy.types.Context) -> bool:
        wanted = _with_extension(self.filepath)
        changed = wanted != self.filepath
        self.filepath = wanted
        return changed

    def execute(self, _context: bpy.types.Context) -> set[str]:
        host = environment(refresh=True).host
        app = _app_folder(host)
        if app is None or not self.profile:
            return fail(self, f"{host.name} not found")
        target = Path(bpy.path.abspath(_with_extension(self.filepath)))
        try:
            if not host.is_opendeck:
                profiles.export_elgato(app, self.profile, target)
                return finish(self, f"Profile exported: {target}", [_next_step(host)])
            device, _, name = self.profile.partition("|")
            profile = profiles.read_opendeck(app, device, name, host.models.get(device))
            profiles.write_elgato(profile, target)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.exception("profile export failed")
            return fail(self, f"Export failed: {exc}")
        return finish(
            self,
            f"“{profile.name}” exported ({_count(len(profile.numbers), 'page')}, "
            f"{_count(profile.key_count, 'key')}): {target}",
            [*profiles.describe_skipped(profile.skipped), _next_step(host)],
        )


class BCB_OT_export_opendeck_profile(bpy.types.Operator):
    bl_idname = "bcb.export_opendeck_profile"
    bl_label = "Export for OpenDeck"
    bl_description = (
        "Save a profile as it is now, with the keys of every plugin, their settings and icons, "
        "in a .zip of pages to install on another computer with OpenDeck"
    )

    profile: bpy.props.EnumProperty(name="Profile", items=_list_profiles)  # type: ignore[valid-type]
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")  # type: ignore[valid-type]
    filter_glob: bpy.props.StringProperty(  # type: ignore[valid-type]
        default=f"*{profiles.ARCHIVE_EXTENSION}", options={"HIDDEN"}
    )
    check_existing: bpy.props.BoolProperty(  # type: ignore[valid-type]
        default=True, options={"HIDDEN"}
    )

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        if not self.profile:
            return fail(self, "No profile to export")
        name = Path(self.profile.partition("|")[2].rstrip("/")).name
        stem = f"{_safe_name(name)}{profiles.ARCHIVE_SUFFIX}"
        self.filepath = str(Path.home() / f"{stem}{profiles.ARCHIVE_EXTENSION}")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def check(self, _context: bpy.types.Context) -> bool:
        wanted = _with_extension(self.filepath, profiles.ARCHIVE_EXTENSION)
        changed = wanted != self.filepath
        self.filepath = wanted
        return changed

    def execute(self, _context: bpy.types.Context) -> set[str]:
        host = environment(refresh=True).host
        app = _app_folder(host)
        if app is None or not host.is_opendeck or not self.profile:
            return fail(self, "OpenDeck not found")
        path = _with_extension(self.filepath, profiles.ARCHIVE_EXTENSION)
        target = Path(bpy.path.abspath(path))
        device, _, name = self.profile.partition("|")
        try:
            pages, keys = profiles.export_opendeck(app, device, name, target)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.exception("profile export failed")
            return fail(self, f"Export failed: {exc}")
        return finish(
            self,
            f"“{name.rstrip('/')}” exported for OpenDeck ({_count(pages, 'page')}, "
            f"{_count(keys, 'key')}): {target}",
            ["On the other computer: install the plugin, then “Install a Stream Deck or "
             "OpenDeck profile” here"],
        )


class BCB_OT_import_profile(bpy.types.Operator):
    bl_idname = "bcb.import_profile"
    bl_label = "Open profile"
    bl_description = (
        "Install a .streamDeckProfile file, or a zip of pages made for OpenDeck, all of it or "
        "only the pages you choose"
    )

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")  # type: ignore[valid-type]
    filter_glob: bpy.props.StringProperty(  # type: ignore[valid-type]
        default=profiles.OPEN_GLOB, options={"HIDDEN"}
    )

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, _context: bpy.types.Context) -> set[str]:
        global _opened
        file = Path(bpy.path.abspath(self.filepath))
        try:
            _opened = _open(file)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.warning("unreadable profile %s: %s", file, exc)
            return fail(self, f"Profile not opened: {exc}")
        bpy.ops.bcb.install_profile("INVOKE_DEFAULT")
        return {"FINISHED"}


def _open(file: Path) -> tuple[Path, profiles.Profile, share.Info | None]:
    """The pages of a file to install, whichever app it was made for."""
    if not profiles.holds_opendeck_pages(file):
        return file, profiles.read_elgato(file), share.read_info(file)
    host = environment().host
    profile = profiles.read_opendeck_archive(
        file, _app_folder(host) if host.is_opendeck else None, host.is_opendeck
    )
    # The Elgato side reads a .streamDeckProfile: the same pages, in its format.
    copy = Path(tempfile.mkdtemp(prefix="bananadeck-")) / f"{profile.name}{profiles.EXTENSION}"
    profiles.write_elgato(profile, copy)
    return copy, profile, share.read_info(file)


class BCB_PG_profile_page(bpy.types.PropertyGroup):
    number: bpy.props.IntProperty()  # type: ignore[valid-type]
    label: bpy.props.StringProperty()  # type: ignore[valid-type]
    use: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Install this page", default=True
    )


def _toggle_all(self: bpy.types.OperatorProperties, _context: bpy.types.Context) -> None:
    for page in self.pages:
        page.use = self.all_pages


class BCB_OT_install_profile(bpy.types.Operator):
    bl_idname = "bcb.install_profile"
    bl_label = "Install profile"
    bl_options = {"INTERNAL"}

    pages: bpy.props.CollectionProperty(type=BCB_PG_profile_page)  # type: ignore[valid-type]
    all_pages: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="All pages", default=True, update=_toggle_all
    )
    device: bpy.props.EnumProperty(name="Stream Deck", items=_list_decks)  # type: ignore[valid-type]
    profile_name: bpy.props.StringProperty(name="Name")  # type: ignore[valid-type]
    into_existing: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Put the pages in the existing profile",
        description=(
            "The chosen pages replace those with the same numbers, which are moved to a backup "
            "folder; the other pages stay. Unchecked: a separate profile is created"
        ),
        default=False,
    )

    with_scripts: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="I have read these scripts: install them",
        description=(
            "A script can do anything on this computer. Unchecked: the pages are installed "
            "without the keys that run a script"
        ),
        default=False,
        options={"SKIP_SAVE"},
    )

    follow: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="Follow the Blender mode",
        description=(
            "The pages go in the profile the plugin switches with the Blender mode, in place of "
            "those with the same numbers, which are kept in a backup folder with OpenDeck. "
            "Unchecked: an ordinary profile, which does not follow the mode"
        ),
        default=True,
    )

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        if _opened is None:
            return {"CANCELLED"}
        _, profile, _ = _opened
        host = environment(refresh=True).host
        self.with_scripts = False  # asked again for every file
        self.pages.clear()
        for number in profile.numbers:
            page = profile.pages[number]
            item = self.pages.add()
            item.number = number
            count = len(page.keys) + len(page.dials)
            item.label = f"{number} {page.name}".strip() + f" ({_count(count, 'key')})"
        self.profile_name = profiles.opendeck_name(profile)
        if host.is_opendeck:
            usable = [d for d in host.devices if host.models.get(d)]
            if not usable:
                return fail(self, "No Stream Deck known to OpenDeck: plug it in and open OpenDeck")
            same = [d for d in usable if host.models[d] == profile.model]
            self.device = (same or usable)[0]
        return context.window_manager.invoke_props_dialog(
            self, width=620, title=f"Install “{profile.name}”", confirm_text="Install"
        )

    def draw(self, _context: bpy.types.Context) -> None:
        layout = self.layout
        if _opened is None:
            return
        _, profile, info = _opened
        host = environment().host
        app = _app_folder(host)
        if info is not None:
            about = layout.column(align=True)
            about.label(text=info.credit, icon="COMMUNITY")
            for line in textwrap.wrap(info.description, _WRAP):
                about.label(text=line, icon="BLANK1")
        if host.is_opendeck and app is not None:
            column = layout.column()
            column.use_property_split = True
            column.prop(self, "device")
            if not self.follow:
                column.prop(self, "profile_name")
            if profile.model and host.models.get(self.device) != profile.model:
                layout.label(
                    text=f"Made for a {profile.model}: keys that do not fit are left out",
                    icon="INFO",
                )
            layout.prop(self, "follow")
            name = profiles.opendeck_name(profile, self.profile_name)
            changes = self.follow
            if not self.follow and profiles.opendeck_has(app, self.device, name):
                layout.prop(self, "into_existing")
                changes = self.into_existing
            if changes and host.running:
                layout.label(text="Close OpenDeck before installing", icon="ERROR")
        else:
            layout.prop(self, "follow")
        layout.prop(self, "all_pages")
        grid = layout.box().grid_flow(row_major=True, columns=3, align=True)
        for page in self.pages:
            grid.prop(page, "use", text=page.label)
        if info is not None:
            # Pages from someone else: what their keys do, before they are installed.
            chosen = {page.number for page in self.pages if page.use}
            keys = layout.column(align=True)
            for line in share.describe(profile, chosen):
                for index, part in enumerate(textwrap.wrap(line, _WRAP)):
                    keys.label(text=part, icon="DOT" if index == 0 else "BLANK1")
        self._draw_scripts(layout, profile, info)

    def _draw_scripts(
        self, layout: bpy.types.UILayout, profile: profiles.Profile, info: share.Info | None
    ) -> None:
        """Scripts the chosen pages run: a warning, their first lines, and the user's word."""
        wanted = share.script_keys(profile, {page.number for page in self.pages if page.use})
        if not wanted:
            return
        scripts = info.scripts if info is not None else {}
        box = layout.box()
        box.alert = True
        box.label(text="These pages run Python scripts", icon="ERROR")
        column = box.column(align=True)
        for line in (
            "A script can do anything on your computer: read, change or delete your files.",
            "Read them, and install them only if you trust who made these pages.",
        ):
            column.label(text=line, icon="BLANK1")
        for name, keys in sorted(wanted.items()):
            source = scripts.get(name)
            part = box.column(align=True)
            if source is None:
                part.label(text=f"{name}: not in the file, its keys are left out", icon="X")
                continue
            lines = source.splitlines()
            part.label(text=f"{name} ({_count(len(lines), 'line')}, {_count(keys, 'key')})",
                       icon="FILE_SCRIPT")
            for line in lines[:_SCRIPT_PREVIEW]:
                part.label(text=line.expandtabs(4)[:_WRAP + 20] or " ", icon="BLANK1")
            if len(lines) > _SCRIPT_PREVIEW:
                part.label(text=f"… {_count(len(lines) - _SCRIPT_PREVIEW, 'more line')}",
                           icon="BLANK1")
        if any(name in scripts for name in wanted):
            box.operator(BCB_OT_read_shared_scripts.bl_idname, icon="TEXT")
            box.prop(self, "with_scripts")

    def execute(self, _context: bpy.types.Context) -> set[str]:
        host = environment(refresh=True).host
        app = _app_folder(host)
        if app is None or not host.installed or _opened is None:
            return fail(self, f"{host.name} not found")
        file, profile, info = _opened
        chosen = {page.number for page in self.pages if page.use}
        written: list[Path] = []
        try:
            if share.script_keys(profile, chosen):
                # Scripts of the chosen pages only; without the user's word, none.
                picked = replace(profile, pages=[
                    page if n in chosen else profiles.Page() for n, page in enumerate(profile.pages)
                ])
                profile, written = share.install_scripts(
                    picked, info, share.scripts_folder(), self.with_scripts
                )
                if not host.is_opendeck:
                    # The Elgato side reads a file: give it the pages as they are now.
                    folder = Path(tempfile.mkdtemp(prefix="bananadeck-"))
                    file = folder / file.name
                    profiles.write_elgato(profile, file)
            if not host.is_opendeck:
                if self.follow:
                    return self._give_to_plugin(file, profile, chosen)
                return self._open_in_app(file, profile, chosen)
            # Followed: the pages go in the profile the plugin switches, whatever their name.
            name = p.PROFILE_NAME if self.follow else self.profile_name
            into_existing = self.follow or self.into_existing
            if into_existing and opendeck.is_running():
                raise profiles.ProfileError(
                    "Close OpenDeck to change an existing profile, then try again"
                )
            done = profiles.install_opendeck(
                profile, app, self.device, host.models[self.device] or "", name,
                chosen, into_existing,
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
            log.exception("profile install failed")
            return fail(self, f"Profile not installed: {exc}")
        notes = profiles.describe_skipped(done.skipped)
        if written:
            notes.append(f"{_count(len(written), 'script')} installed in {written[0].parent}")
        wanted = profiles.opendeck_name(profile, name)
        if done.name != wanted:
            note = f"“{wanted}” already exists and was kept."
            if wanted == p.PROFILE_NAME:
                note += " It is the one that follows the Blender mode, the new one does not"
            notes.append(note)
        if done.replaced:
            notes.append(f"Previous pages moved to {done.replaced}")
        if self.follow:
            notes.append("Open OpenDeck: the pages show when Blender is in their mode or editor")
        else:
            notes.append("Choose it in OpenDeck. If it is not in the list, restart OpenDeck")
        return finish(
            self,
            f"“{done.name}” installed on {p.deck_label(host, self.device)} "
            f"({_count(done.pages, 'page')}, {_count(done.keys, 'key')})",
            notes,
        )

    def _give_to_plugin(self, file: Path, profile: profiles.Profile, chosen: set[int]) -> set[str]:
        """Elgato app: only the plugin's own profiles can follow the mode, so it installs them."""
        if not chosen:
            raise profiles.ProfileError("No page chosen")
        transport = plugin_transport()
        if transport is None or not transport.is_active:
            raise profiles.ProfileError("The BananaDeck bridge is stopped")
        reply = transport.profile_install(str(file), sorted(chosen))
        if reply.get("status") != "ok":
            hint = (
                ". Open the Stream Deck app and update the plugin with “Install everything”"
                if reply.get("code") in (503, 504)
                else ""
            )
            raise profiles.ProfileError(f"{reply.get('error', 'refused by the plugin')}{hint}")
        done = reply.get("result") or {}
        name = done.get("profile", profile.name)
        notes = ["If the Stream Deck app asks to install the profile, accept"]
        if done.get("used_before"):
            notes.append(f"Delete the older “{name}” in the app first, it would be shown instead")
        notes.append("To go back: “Plugin settings” of any BananaDeck key in the app")
        pages = _count(int(done.get("pages", len(chosen))), "page")
        return finish(self, f"“{name}” given to the plugin ({pages})", notes)

    def _open_in_app(self, file: Path, profile: profiles.Profile, chosen: set[int]) -> set[str]:
        """The Elgato app installs a whole file: a choice of pages makes a new one, next to it."""
        if not chosen:
            raise profiles.ProfileError("No page chosen")
        if chosen != set(profile.numbers):
            profile = replace(profile, pages=[profile.pages[n] for n in sorted(chosen)])
            file = file.with_name(f"{file.stem} ({_count(len(chosen), 'page')}){file.suffix}")
            profiles.write_elgato(profile, file)
        r.open_with_default_app(file)
        return finish(self, f"“{profile.name}” opened in the Stream Deck app: {file}", [])


class BCB_OT_read_shared_scripts(bpy.types.Operator):
    bl_idname = "bcb.read_shared_scripts"
    bl_label = "Read the scripts in the Text Editor"
    bl_description = (
        "Put the full code of the scripts of this file in the Text Editor of Blender, to read "
        "it. Nothing is installed or run"
    )
    bl_options = {"INTERNAL"}

    def execute(self, _context: bpy.types.Context) -> set[str]:
        info = _opened[2] if _opened is not None else None
        if info is None or not info.scripts:
            return {"CANCELLED"}
        for name, source in sorted(info.scripts.items()):
            title = f"BananaDeck shared: {name}"
            text = bpy.data.texts.get(title) or bpy.data.texts.new(title)
            text.clear()
            text.write(source)
        self.report(
            {"INFO"},
            f"{_count(len(info.scripts), 'script')} to read in the Text Editor "
            "(Scripting workspace), named “BananaDeck shared: …”",
        )
        return {"FINISHED"}


def _read_for_sharing(host: p.Host, app: Path, chosen: str) -> profiles.Profile:
    """The profile `chosen` (a value of `_list_profiles`) as it is now."""
    if host.is_opendeck:
        device, _, name = chosen.partition("|")
        return profiles.read_opendeck(app, device, name, host.models.get(device))
    with tempfile.TemporaryDirectory(prefix="bananadeck-") as folder:
        file = Path(folder) / f"profile{profiles.EXTENSION}"
        profiles.export_elgato(app, chosen, file)
        return profiles.read_elgato(file)


class BCB_OT_share_pages(bpy.types.Operator):
    bl_idname = "bcb.share_pages"
    bl_label = "Share pages"
    bl_description = (
        "Make a file of the pages you choose, with your name, to give to other BananaDeck "
        "users. Scripts run by the keys are included; paths of your computer are not"
    )

    profile: bpy.props.EnumProperty(name="Profile", items=_list_profiles)  # type: ignore[valid-type]
    pages: bpy.props.CollectionProperty(type=BCB_PG_profile_page)  # type: ignore[valid-type]
    all_pages: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="All pages", default=True, update=_toggle_all
    )
    title: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="Name", description="Name of these pages, such as “Sculpt for characters”"
    )
    author: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="Your name", description="Shown with the pages. A nickname is fine"
    )
    about: bpy.props.StringProperty(  # type: ignore[valid-type]
        name="Description", description="What these pages are for, in a sentence or two"
    )
    file_format: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Format",
        description="Kind of file to make. The add-on installs both, in OpenDeck and in the "
        "Stream Deck app",
        items=(
            ("ELGATO", "Stream Deck (.streamDeckProfile)",
             "A profile file as the Elgato Stream Deck app makes them"),
            ("OPENDECK", "OpenDeck (.zip)", "A zip of the pages as OpenDeck keeps them"),
        ),
    )

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        global _sharing
        host = environment(refresh=True).host
        app = _app_folder(host)
        if app is None or not self.profile:
            return fail(self, "No profile to share")
        try:
            _sharing = _read_for_sharing(host, app, self.profile)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.exception("profile not read for sharing")
            return fail(self, f"Profile not read: {exc}")
        self.pages.clear()
        for number in _sharing.numbers:
            page = _sharing.pages[number]
            item = self.pages.add()
            item.number = number
            count = len(page.keys) + len(page.dials)
            item.label = f"{number} {page.name}".strip() + f" ({_count(count, 'key')})"
        self.title = self.title or _sharing.name
        return context.window_manager.invoke_props_dialog(
            self, width=620, title="Share pages", confirm_text="Choose where to save"
        )

    def _prepared(self) -> tuple[profiles.Profile, share.Info, list[str]]:
        if _sharing is None:
            raise profiles.ProfileError("No profile to share")
        version = "{}.{}".format(*bpy.app.version[:2])
        info = share.Info(
            name=self.title, author=self.author, description=self.about, blender=version
        )
        chosen = {page.number for page in self.pages if page.use}
        return share.prepare(_sharing, chosen, info, Path.home())

    def draw(self, _context: bpy.types.Context) -> None:
        layout = self.layout
        column = layout.column()
        column.use_property_split = True
        column.prop(self, "title")
        column.prop(self, "author")
        column.prop(self, "about")
        column.prop(self, "file_format")
        layout.prop(self, "all_pages")
        grid = layout.box().grid_flow(row_major=True, columns=3, align=True)
        for page in self.pages:
            grid.prop(page, "use", text=page.label)
        try:
            notes = self._prepared()[2]
        except (profiles.ProfileError, OSError) as exc:
            notes = [str(exc)]
        box = layout.column(align=True)
        for note in notes:
            for index, part in enumerate(textwrap.wrap(note, _WRAP)):
                box.label(text=part, icon="INFO" if index == 0 else "BLANK1")
        for index, part in enumerate(textwrap.wrap(
            f"Shared under the {share.LICENSE} license: anyone can use and change these pages, "
            "and must name you.", _WRAP,
        )):
            box.label(text=part, icon="COMMUNITY" if index == 0 else "BLANK1")

    def execute(self, _context: bpy.types.Context) -> set[str]:
        global _to_share
        try:
            _to_share = (*self._prepared(), self.file_format == "OPENDECK")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            return fail(self, f"Pages not shared: {exc}")
        bpy.ops.bcb.save_shared_pages("INVOKE_DEFAULT")
        return {"FINISHED"}


class BCB_OT_save_shared_pages(bpy.types.Operator):
    bl_idname = "bcb.save_shared_pages"
    bl_label = "Save the shared pages"
    bl_options = {"INTERNAL"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")  # type: ignore[valid-type]
    filter_glob: bpy.props.StringProperty(  # type: ignore[valid-type]
        default=profiles.FILTER_GLOB, options={"HIDDEN"}
    )
    check_existing: bpy.props.BoolProperty(  # type: ignore[valid-type]
        default=True, options={"HIDDEN"}
    )

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        if _to_share is None:
            return {"CANCELLED"}
        name = bpy.path.clean_name(_to_share[1].name, replace=" ").strip() or "Pages"
        if _to_share[3]:
            name += profiles.ARCHIVE_SUFFIX
        self.filter_glob = f"*{self._extension()}" if _to_share[3] else profiles.FILTER_GLOB
        self.filepath = str(Path.home() / f"{name}{self._extension()}")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    @staticmethod
    def _extension() -> str:
        for_opendeck = _to_share is not None and _to_share[3]
        return profiles.ARCHIVE_EXTENSION if for_opendeck else profiles.EXTENSION

    def check(self, _context: bpy.types.Context) -> bool:
        wanted = _with_extension(self.filepath, self._extension())
        changed = wanted != self.filepath
        self.filepath = wanted
        return changed

    def execute(self, _context: bpy.types.Context) -> set[str]:
        if _to_share is None:
            return {"CANCELLED"}
        shared, info, notes, for_opendeck = _to_share
        target = Path(bpy.path.abspath(_with_extension(self.filepath, self._extension())))
        try:
            plugins = environment().host.plugins_dir if for_opendeck else None
            if for_opendeck and plugins is None:
                raise profiles.ProfileError("Plugins folder not found")
            left_out = share.write(shared, info, target, plugins)
            notes = [*notes, *profiles.describe_skipped(left_out)]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.exception("shared pages not written")
            return fail(self, f"Pages not shared: {exc}")
        return finish(
            self,
            f"“{info.name}” ready to share ({_count(len(shared.numbers), 'page')}, "
            f"{_count(shared.key_count, 'key')}): {target}",
            [*notes, _SEND],
        )


def _count(number: int, what: str) -> str:
    return f"{number} {what}" if number == 1 else f"{number} {what}s"


def _safe_name(name: str) -> str:
    return bpy.path.clean_name(name, replace=" ").strip() or "Profile"


def _with_extension(path: str, extension: str = profiles.EXTENSION) -> str:
    return path if path.lower().endswith(extension.lower()) else path + extension


def _next_step(host: p.Host) -> str:
    if host.is_opendeck:
        return "On Windows or macOS: install the plugin, then “Install an OpenDeck profile” here"
    return "On Linux: install the plugin, then “Install a Stream Deck or OpenDeck profile” here"


def draw_profiles(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    from .deck_pages_ui import draw_pages

    host = environment().host
    box = layout.box()
    box.label(text="Stream Deck: profiles and pages", icon="FILE_REFRESH")
    draw_pages(box, context)
    box.separator()
    if host.is_opendeck:
        export = "Export an OpenDeck profile to Stream Deck"
        install = "Install a Stream Deck or OpenDeck profile"
    else:
        export = "Export a Stream Deck profile to OpenDeck"
        install = "Install an OpenDeck profile in Stream Deck"
    row = box.row()
    row.enabled = host.installed
    row.operator_menu_enum(BCB_OT_export_profile.bl_idname, "profile", text=export, icon="EXPORT")
    if host.is_opendeck:
        row.operator_menu_enum(
            BCB_OT_export_opendeck_profile.bl_idname, "profile",
            text="Export an OpenDeck profile for OpenDeck", icon="EXPORT",
        )
        row = box.row()
        row.enabled = host.installed
    row.operator(BCB_OT_import_profile.bl_idname, text=install, icon="IMPORT")
    community = box.row()
    community.enabled = host.installed
    community.operator_menu_enum(
        BCB_OT_share_pages.bl_idname, "profile", text="Share pages with the community",
        icon="COMMUNITY",
    )
    community.operator(
        BCB_OT_import_profile.bl_idname, text="Install pages someone shared", icon="IMPORT"
    )
    if host.is_opendeck:
        new = box.row()
        new.enabled = host.installed
        new.operator("bcb.new_page", icon="ADD")
    for icon, line in _last:
        for index, part in enumerate(textwrap.wrap(line, _WRAP)):
            box.label(text=part, icon=icon if index == 0 else "BLANK1")


CLASSES = (
    BCB_PG_profile_page,
    BCB_OT_export_profile,
    BCB_OT_export_opendeck_profile,
    BCB_OT_import_profile,
    BCB_OT_install_profile,
    BCB_OT_read_shared_scripts,
    BCB_OT_share_pages,
    BCB_OT_save_shared_pages,
)
