# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Updates in the preferences: where they come from, and the button that hands a copy
installed from a file over to Blender (see updates.py). BananaDeck only: BlueBerry has none,
extensions.blender.org refuses an add-on that handles its updates."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import bpy

from ..core import coexist
from ..core.versions import is_older
from .updates import REPOSITORY, manifest_version, split_module

_ADDON = __package__.rsplit(".", 1)[0]  # root package of the add-on
_REPOSITORY = REPOSITORY
_NOT_COPIED = ("rna_type", "bl_idname")


def _repository(module: str) -> bpy.types.UserExtensionRepo | None:
    for repo in bpy.context.preferences.extensions.repos:
        if repo.module == module:
            return repo
    return None


def _repository_by_url(url: str) -> bpy.types.UserExtensionRepo | None:
    for repo in bpy.context.preferences.extensions.repos:
        if repo.use_remote_url and repo.remote_url.rstrip("/") == url.rstrip("/"):
            return repo
    return None


def own_repository() -> bpy.types.UserExtensionRepo | None:
    """Repository this copy of the add-on is installed in."""
    split = split_module(_ADDON)
    return _repository(split[0]) if split else None


def _name(module: str = _ADDON) -> str:
    """“BananaDeck” or “BlueBerry”: the add-on this copy is."""
    return coexist.NAMES.get(coexist.addon_id(module), "the add-on")


def _settings(prefs: bpy.types.AddonPreferences) -> dict[str, Any]:
    return {
        prop.identifier: getattr(prefs, prop.identifier)
        for prop in prefs.bl_rna.properties
        if prop.identifier not in _NOT_COPIED and not prop.is_readonly
    }


def _finish(old: str, new: str, settings: dict[str, Any]) -> None:
    """Remove the copy installed from a file, then start the one Blender updates.

    Runs from a timer: this code belongs to the copy that is removed, and an operator cannot
    remove its own class while it runs. Nothing may be imported from the add-on past the removal.
    """
    old_split, old_repo = split_module(old), None
    if old_split is not None:
        old_repo = _repository(old_split[0])
    if old_split is None or old_repo is None:
        return
    restore_save = bpy.context.preferences.use_preferences_save
    try:
        bpy.ops.extensions.package_uninstall(
            repo_directory=old_repo.directory, pkg_id=old_split[1]
        )
        bpy.ops.preferences.addon_enable(module=new)
        addon = bpy.context.preferences.addons.get(new)
        if addon is None or addon.preferences is None:
            print(f"{_name(new)}: {new} could not be enabled, enable it in the preferences")
            return
        for name, value in settings.items():
            try:
                setattr(addon.preferences, name, value)
            except (AttributeError, TypeError, ValueError):
                pass  # a setting the new version no longer has
        restart = getattr(sys.modules.get(new), "restart_server", None)
        if callable(restart):
            restart()  # it started with the default settings
        if restore_save:
            bpy.ops.wm.save_userpref()
        print(f"{_name(new)}: updates now come from Blender ({new})")
    except RuntimeError as error:  # an operator of Blender refused: it said why
        print(f"{_name(new)}: could not finish moving to the repository: {error}")


class BCB_OT_enable_updates(bpy.types.Operator):
    bl_idname = "bcb.enable_updates"
    bl_label = "Get updates from Blender"
    bl_description = (
        "This copy was installed from a file, which Blender never updates. Add the repository "
        "of the add-on to Blender and install the add-on from it: Blender then offers each new "
        "version in Get Extensions. Your settings are kept"
    )

    @classmethod
    def poll(cls, _context: bpy.types.Context) -> bool:
        if not getattr(bpy.app, "online_access", True):
            cls.poll_message_set(
                "Online access is disabled in Blender: allow it in Preferences ▸ System ▸ Network"
            )
            return False
        return True

    def invoke(self, context: bpy.types.Context, _event: bpy.types.Event) -> set[str]:
        return context.window_manager.invoke_props_dialog(
            self, width=560, title="Updates from Blender", confirm_text="Continue"
        )

    def draw(self, _context: bpy.types.Context) -> None:
        col = self.layout.column(align=True)
        col.label(text="Here is what will be done:")
        col.label(text=f"Add this repository to Blender: {_REPOSITORY.url}", icon="LAYER_ACTIVE")
        col.label(text=f"Download the latest {_name()} from it", icon="LAYER_ACTIVE")
        col.label(text="Remove the copy installed from a file, keep your settings",
                  icon="LAYER_ACTIVE")
        col.label(text="Blender then checks that repository when it starts", icon="INFO")

    def execute(self, context: bpy.types.Context) -> set[str]:
        split = split_module(_ADDON)
        addon = context.preferences.addons.get(_ADDON)
        if split is None or addon is None:
            self.report({"ERROR"}, "This copy was not installed as an extension")
            return {"CANCELLED"}
        own_module, pkg_id = split
        repos = context.preferences.extensions.repos
        repo = _repository_by_url(_REPOSITORY.url)
        if repo is not None and repo.module == own_module:
            self.report({"INFO"}, "Blender already updates this copy")
            return {"CANCELLED"}
        added = repo is None
        if repo is None:
            repo = repos.new(
                name=_REPOSITORY.name, module=_REPOSITORY.module, remote_url=_REPOSITORY.url
            )
        was = (repo.enabled, repo.use_sync_on_startup)
        repo.enabled = True
        repo.use_sync_on_startup = True

        def give_up() -> set[str]:
            """Leave Blender's repositories as they were."""
            if added:
                repos.remove(repo)
            else:
                repo.enabled, repo.use_sync_on_startup = was
            return {"CANCELLED"}

        directory, new_module = repo.directory, f"bl_ext.{repo.module}.{pkg_id}"
        try:
            bpy.ops.extensions.repo_sync(repo_directory=directory)
            bpy.ops.extensions.package_install(
                repo_directory=directory, pkg_id=pkg_id, enable_on_install=False
            )
        except RuntimeError as error:
            self.report({"ERROR"}, f"Blender could not install from the repository: {error}")
            return give_up()
        installed = Path(directory) / pkg_id
        version = manifest_version(installed)
        if version is None:
            self.report(
                {"ERROR"},
                "The repository could not be read or does not hold this add-on yet. "
                "Nothing was changed, try again later",
            )
            return give_up()
        current = manifest_version(Path(__file__).resolve().parent)
        if is_older(version, current):
            bpy.ops.extensions.package_uninstall(repo_directory=directory, pkg_id=pkg_id)
            self.report(
                {"WARNING"},
                f"The repository holds v{version}, older than this copy (v{current}): "
                "this copy is kept",
            )
            return give_up()
        settings = _settings(addon.preferences)
        bpy.app.timers.register(
            lambda: _finish(_ADDON, new_module, settings), first_interval=0.1, persistent=True
        )
        self.report({"INFO"}, f"{_name()} v{version} installed: Blender now offers its updates")
        return {"FINISHED"}


def draw(layout: bpy.types.UILayout, _context: bpy.types.Context) -> None:
    """One line in the preferences: where updates come from, or how to get them."""
    repo = own_repository()
    if repo is None:
        return  # not installed as an extension (development copy)
    row = layout.row()
    if repo.use_remote_url:
        row.label(text="Updates: offered by Blender in Get Extensions", icon="CHECKMARK")
        row.prop(repo, "use_sync_on_startup", text="Check when Blender starts")
        return
    row.label(text="Installed from a file: Blender does not offer its updates", icon="INFO")
    row.operator(BCB_OT_enable_updates.bl_idname, icon="INTERNET")


CLASSES = (BCB_OT_enable_updates,)
