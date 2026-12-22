# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""OpenDeck (Linux): install the Stream Deck plugin without the Elgato app. NEVER imports bpy.

The Elgato app does not exist on Linux; OpenDeck (https://github.com/nekename/OpenDeck)
replaces it and loads each plugin from `<config>/plugins/<uuid>.sdPlugin/`. Installing
therefore means extracting that folder from the embedded `.streamDeckPlugin` package, then
asking OpenDeck to (re)load it.

Established from OpenDeck 2.14's code then by trial (CachyOS):
- `--reload-plugin <id>` loads a new or replaced plugin, without a restart. We send it
  over D-Bus (`ExecuteCallback` of its single instance): relaunching the `opendeck` binary
  with these arguments restarts the application.
- The “Blender” profile embedded in the plugin is not imported by OpenDeck: the installer
  copies its pages for a Stream Deck XL, the plugin creates them for the other models.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath

FLATPAK_ID = "me.amankhanna.opendeck"
INSTALL_URL = "https://github.com/nekename/OpenDeck#installation"

# Identifiers of the plugin before BananaDeck, the latest first.
OLD_PLUGIN_UUIDS = ("jaipasdblazz.blend-my-deck", "com.jaipasdblazz.b3d-st")

_DBUS_DEST = f"{FLATPAK_ID}.SingleInstance"
_DBUS_PATH = "/me/amankhanna/opendeck/SingleInstance"
_DBUS_IFACE = "org.SingleInstance.DBus"
_DBUS_TIMEOUT = 3.0  # called from a button: never freeze Blender for long


def config_dirs(env: Mapping[str, str] | None = None, home: Path | None = None) -> list[Path]:
    """Possible OpenDeck configuration folders: native then Flatpak."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    xdg = env.get("XDG_CONFIG_HOME") or str(home / ".config")
    return [Path(xdg) / "opendeck", home / ".var" / "app" / FLATPAK_ID / "config" / "opendeck"]


def config_dir(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path | None:
    """Existing OpenDeck configuration folder (created on its first launch)."""
    return next((d for d in config_dirs(env, home) if d.is_dir()), None)


def is_installed(env: Mapping[str, str] | None = None, home: Path | None = None) -> bool:
    """OpenDeck installed: binary in the PATH, or already launched once (config present)."""
    return shutil.which("opendeck") is not None or config_dir(env, home) is not None


def plugins_dir(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path:
    """Plugins folder (created if needed at install time); native by default."""
    base = config_dir(env, home) or config_dirs(env, home)[0]
    return base / "plugins"


def install_plugin(
    bundle: Path,
    plugins: Path,
    plugin_dir_name: str,
    check: Callable[[], None] = lambda: None,
) -> Path:
    """Extract `<plugin_dir_name>/` from the package into `plugins`, replacing the old version.

    Replacement is done by renaming (same disk): OpenDeck never sees a
    half-written folder. Raises ValueError if the package contains anything but that folder.
    `check` may raise to cancel, until the replacement: the old version is then untouched.
    """
    prefix = f"{plugin_dir_name}/"
    with zipfile.ZipFile(bundle) as archive:
        names = archive.namelist()
        for name in names:
            path = PurePosixPath(name)
            if not name.startswith(prefix) or path.is_absolute() or ".." in path.parts:
                raise ValueError(f"unexpected entry in the package: {name}")
        if not any(name == f"{prefix}manifest.json" for name in names):
            raise ValueError("package without manifest.json")
        plugins.mkdir(parents=True, exist_ok=True)
        # Staged next to the plugins/ folder (same disk, out of its sight).
        staging = Path(tempfile.mkdtemp(prefix=".bcb-install-", dir=plugins.parent))
        try:
            for name in names:
                check()
                archive.extract(name, staging)
            _restore_modes(archive, staging)
            check()
            target = plugins / plugin_dir_name
            previous = staging / "previous"
            if target.exists():
                target.rename(previous)
            try:
                (staging / plugin_dir_name).rename(target)
            except OSError:
                if previous.exists():  # otherwise deleted with the staging folder
                    previous.rename(target)
                raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return target


def is_running() -> bool:
    """OpenDeck currently running (its profiles are then in memory: do not edit the files)."""
    try:
        result = subprocess.run(  # noqa: S603, S607 - fixed arguments, no shell
            ["pgrep", "-x", "opendeck"], capture_output=True, timeout=_DBUS_TIMEOUT, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


_KEPT_BACKUPS = 5


def backup_profiles(config: Path, check: Callable[[], None] = lambda: None) -> Path | None:
    """Copy of the profiles before an install, the last few are kept. None without profiles.

    `check` may raise to cancel: the unfinished copy is removed.
    """
    profiles = config / "profiles"
    if not profiles.is_dir():
        return None
    folder = config / "bananadeck-backups"
    folder.mkdir(exist_ok=True)
    target = folder / time.strftime("%Y%m%d-%H%M%S")
    if not target.exists():

        def copy(source: str, destination: str) -> None:
            check()
            shutil.copy2(source, destination)

        try:
            shutil.copytree(profiles, target, copy_function=copy)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
    for old in sorted(p for p in folder.iterdir() if p.is_dir())[:-_KEPT_BACKUPS]:
        shutil.rmtree(old, ignore_errors=True)
    return target


def keys_use(config: Path, uuid: str) -> bool:
    """Some keys of the saved pages belong to the plugin `uuid`."""
    wanted = uuid.encode()
    for page in (config / "profiles").rglob("*.json"):
        try:
            if wanted in page.read_bytes():
                return True
        except OSError:
            continue
    return False


def _settings_file(config: Path, plugin_dir_name: str) -> Path:
    return config / "settings" / f"{plugin_dir_name}.json"


def _saved_settings(config: Path, plugin_dir_name: str) -> dict[str, object]:
    """Settings of the plugin, or those of its older identifiers until it is installed."""
    names = (plugin_dir_name, *(f"{uuid}.sdPlugin" for uuid in OLD_PLUGIN_UUIDS))
    files = (_settings_file(config, name) for name in names)
    return next((_read_settings(path) for path in files if path.is_file()), {})


def _read_settings(path: Path) -> dict[str, object]:
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def read_settings(config: Path, plugin_dir_name: str) -> dict[str, object]:
    """Settings of the plugin as OpenDeck saved them, empty before the first change."""
    return _saved_settings(config, plugin_dir_name)


def read_decks_off(config: Path, plugin_dir_name: str) -> tuple[str, ...] | None:
    """Stream Decks the plugin leaves alone (its `decks_off` setting). None: never chosen."""
    decks = _saved_settings(config, plugin_dir_name).get("decks_off")
    return tuple(str(d) for d in decks) if isinstance(decks, list) else None


def write_decks_off(config: Path, plugin_dir_name: str, decks: tuple[str, ...]) -> None:
    """Change that setting only. The plugin reads it at each page switch, even when running."""
    update_settings(config, plugin_dir_name, {"decks_off": list(decks)})


def read_pages_off(config: Path, plugin_dir_name: str) -> dict[str, tuple[int, ...]] | None:
    """Pages the plugin leaves out, per Stream Deck (its `pages_off` setting). None: never
    chosen."""
    raw = _saved_settings(config, plugin_dir_name).get("pages_off")
    if not isinstance(raw, dict):
        return None
    return {
        str(deck): tuple(sorted({n for n in numbers if type(n) is int and n >= 0}))
        for deck, numbers in raw.items()
        if isinstance(numbers, list) and numbers
    }


def write_pages_off(
    config: Path, plugin_dir_name: str, pages_off: Mapping[str, tuple[int, ...]]
) -> None:
    """Change that setting only, like `write_decks_off`."""
    saved = {deck: list(off) for deck, off in sorted(pages_off.items()) if off}
    update_settings(config, plugin_dir_name, {"pages_off": saved})


def update_settings(config: Path, plugin_dir_name: str, changes: Mapping[str, object]) -> None:
    """Change those settings only. A running plugin reads them after `refresh_settings`."""
    path = _settings_file(config, plugin_dir_name)
    settings = _saved_settings(config, plugin_dir_name) | dict(changes)
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f".{path.name}.bcb")
    staging.write_text(json.dumps(settings), encoding="utf-8")
    staging.replace(path)


_MODELS = {
    (32, 0): "XL", (15, 0): "Standard", (6, 0): "Mini", (8, 4): "Plus", (8, 0): "Neo",
    (10, 0): "Neo",  # with its two touch points
}


def deck_model(config: Path, device: str) -> str | None:
    """Model of a Stream Deck, from the size of one of its saved pages. None: unknown."""
    for page in sorted((config / "profiles" / device).rglob("*.json")):
        try:
            content = json.loads(page.read_text(encoding="utf-8"))
            return _MODELS.get((len(content["keys"]), len(content["sliders"])))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def needs_migration(config: Path, old_uuids: Iterable[str]) -> bool:
    """An old plugin is still installed, or already uninstalled while keys still point to it."""
    return any(
        (config / "plugins" / f"{uuid}.sdPlugin").is_dir() or keys_use(config, uuid)
        for uuid in old_uuids
    )


def migrate_plugin(config: Path, old_uuids: Sequence[str], new_uuid: str) -> Path | None:
    """Move keys and settings from old plugin identifiers to the new one, then retire these plugins.

    `old_uuids`: the latest first, its settings win. OpenDeck must be stopped. Originals
    (profiles, settings, plugin folders) are kept in the returned backup folder; None if there
    is nothing to move.
    """
    if not needs_migration(config, old_uuids):
        return None
    backup = config / f"bananadeck-migration-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir()
    profiles = config / "profiles"
    if profiles.is_dir():
        shutil.copytree(profiles, backup / "profiles")
        for page in profiles.rglob("*.json"):
            content = moved = page.read_bytes()
            for uuid in old_uuids:
                moved = moved.replace(uuid.encode(), new_uuid.encode())
            if moved != content:
                page.write_bytes(moved)
    new_settings = config / "settings" / f"{new_uuid}.sdPlugin.json"
    for uuid in old_uuids:
        old_settings = config / "settings" / f"{uuid}.sdPlugin.json"
        if old_settings.is_file():
            shutil.copy2(old_settings, backup)
            if new_settings.exists():
                old_settings.unlink()
            else:
                old_settings.rename(new_settings)
    # Last: as long as an old plugin is there, an interrupted migration runs again.
    for uuid in old_uuids:
        old_plugin = config / "plugins" / f"{uuid}.sdPlugin"
        if old_plugin.is_dir():
            old_plugin.rename(backup / old_plugin.name)
    return backup


def _restore_modes(archive: zipfile.ZipFile, root: Path) -> None:
    """Make the plugin binaries executable: `extractall` loses the zip's Unix permissions.

    Zip permissions when it carries them (CI package), otherwise every file in `bin/`:
    OpenDeck runs the native binary directly (Rust plugin).
    """
    for info in archive.infolist():
        if info.is_dir():
            continue
        mode = (info.external_attr >> 16) & 0o777
        in_bin = "bin" in PurePosixPath(info.filename).parts[1:-1]
        if mode & 0o111 or (mode == 0 and in_bin):
            path = root / info.filename
            path.chmod(path.stat().st_mode | 0o755)


def reload_plugin(plugin_id: str) -> bool:
    """Ask OpenDeck to (re)load `plugin_id`, without restarting it (session D-Bus).

    False if OpenDeck is not running (it will load the plugin on its next launch) or
    if neither `busctl` nor `gdbus` is available.
    """
    return _call_opendeck("--reload-plugin", plugin_id)


def refresh_settings(plugin_dir_name: str) -> bool:
    """Make OpenDeck send the plugin its saved settings again. False if it is not running."""
    message = {"event": "getGlobalSettings", "context": plugin_dir_name}
    return _call_opendeck("--process-message", json.dumps(message))


def _call_opendeck(*arguments: str) -> bool:
    """Run a command line in the OpenDeck already open, over D-Bus."""
    argv = ["opendeck", *arguments]
    commands = [
        ["busctl", "--user", "--", "call", _DBUS_DEST, _DBUS_PATH, _DBUS_IFACE,
         "ExecuteCallback", "ass", str(len(argv)), *argv, "/"],
        ["gdbus", "call", "--session", "--dest", _DBUS_DEST, "--object-path", _DBUS_PATH,
         "--method", f"{_DBUS_IFACE}.ExecuteCallback",
         "[" + ", ".join(_gvariant_string(a) for a in argv) + "]", "'/'"],
    ]
    for command in commands:
        try:
            result = subprocess.run(  # noqa: S603 - fixed arguments, no shell
                command, capture_output=True, timeout=_DBUS_TIMEOUT, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return True
    return False


def _gvariant_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
