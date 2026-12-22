# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Full install of the native Stream Deck plugin (Rust), depending on the OS. NEVER imports bpy.

The goal: an artist installs the extension, opens its preferences, clicks “Install everything”.
This module decides WHAT to do (`detect` then `make_plan`); run.py knows how to do it
(`run_step`). The Blender interface (installer/ui.py) shows the plan, has it confirmed, then
runs it in a separate thread.

Where the plugin comes from, from simplest to heaviest:
1. `bundled`: the `.streamDeckPlugin` package embedded in the extension (binaries
   prebuilt for the three OSes by the BananaDeck repository's CI). Nothing to download.
2. `release`: the same package, taken from the plugin's latest GitHub release.
3. `build`: local build (`cargo build --release`) from a source folder or
   the repository archive; installs Rust via rustup if missing. For developers, or
   a platform without a binary (Linux aarch64 if the CI did not produce it).

Then the host: Elgato app (Windows, macOS) which installs the package it is given, or
OpenDeck (Linux) where the plugin is extracted into `plugins/` and the “Blender” profile
(one page per mode) is copied for each known device. Nothing existing is overwritten.

The plugin is only ever replaced by a newer version, never by an older one (`is_update`).

Whatever needs administrator rights (OpenDeck itself, the Elgato app, the
system build libraries) is never run: the plan says so, with the
command or link to follow.
"""

from __future__ import annotations

import json
import os
import platform as _platform
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from ...core.versions import is_older, is_update
from .. import opendeck

PLUGIN_UUID = "jaipasdblazz.banana-deck"
OLD_PLUGIN_UUIDS = opendeck.OLD_PLUGIN_UUIDS  # an installed copy is migrated (OpenDeck)
PLUGIN_DIR = f"{PLUGIN_UUID}.sdPlugin"
PACKAGE_NAME = f"{PLUGIN_UUID}.streamDeckPlugin"
PROFILE_NAME = "Blender"  # name expected by the plugin (“Profile” setting, default “Blender”)
PROFILE_IN_PLUGIN = PurePosixPath("profiles", "opendeck", PROFILE_NAME)

REPO = "JaiPasDBlaZz/BananaDeck"
RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
SOURCE_URL = f"https://codeload.github.com/{REPO}/tar.gz/refs/heads/main"
RUSTUP_UNIX_URL = "https://sh.rustup.rs"
RUSTUP_WINDOWS_URL = (
    "https://static.rust-lang.org/rustup/dist/{arch}-pc-windows-msvc/rustup-init.exe"
)
ELGATO_URL = "https://www.elgato.com/downloads"
MSVC_URL = "https://visualstudio.microsoft.com/visual-cpp-build-tools/"

BUNDLED_PACKAGE = Path(__file__).resolve().parents[1] / PACKAGE_NAME


# Plugin sources.
SOURCE_BUNDLED = "bundled"
SOURCE_RELEASE = "release"
SOURCE_BUILD = "build"


# --------------------------------------------------------------------------- platform


@dataclass(frozen=True, slots=True)
class Platform:
    system: str  # "linux" | "windows" | "macos" | other
    machine: str  # "x86_64" | "aarch64" | other

    @property
    def label(self) -> str:
        names = {"linux": "Linux", "windows": "Windows", "macos": "macOS"}
        return f"{names.get(self.system, self.system)} {self.machine}"


def current_platform() -> Platform:
    if sys.platform == "win32":
        system = "windows"
    elif sys.platform == "darwin":
        system = "macos"
    elif sys.platform.startswith("linux"):
        system = "linux"
    else:
        system = sys.platform
    machine = _platform.machine().lower()
    machine = {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    return Platform(system, machine)


def binary_name(plat: Platform) -> str:
    """Name of the plugin binary in `bin/` (see the manifest's CodePath*)."""
    if plat.system == "windows":
        return "banana-deck.exe"
    if plat.system == "macos":
        return "banana-deck-macos"  # universal binary x86_64 + aarch64
    return f"banana-deck-linux-{plat.machine}"


# --------------------------------------------------------------------------- package


@dataclass(frozen=True, slots=True)
class PackageInfo:
    version: str | None
    binaries: frozenset[str]
    has_opendeck_profile: bool
    has_elgato_profile: bool

    def supports(self, plat: Platform) -> bool:
        return binary_name(plat) in self.binaries


def read_package(package: Path) -> PackageInfo | None:
    """What a `.streamDeckPlugin` contains (None if it is missing or unreadable)."""
    if not package.is_file():
        return None
    prefix = f"{PLUGIN_DIR}/"
    try:
        with zipfile.ZipFile(package) as archive:
            names = archive.namelist()
            version = None
            if f"{prefix}manifest.json" in names:
                version = _read_version(archive.read(f"{prefix}manifest.json"))
    except (OSError, zipfile.BadZipFile):
        return None
    binaries = frozenset(
        n[len(f"{prefix}bin/") :]
        for n in names
        if n.startswith(f"{prefix}bin/") and not n.endswith("/")
    )
    profile_prefix = f"{prefix}{PROFILE_IN_PLUGIN}/"
    return PackageInfo(
        version=version,
        binaries=binaries,
        has_opendeck_profile=any(
            n.startswith(profile_prefix) and n.endswith(".json") for n in names
        ),
        has_elgato_profile=any(n.endswith(".streamDeckProfile") for n in names),
    )


def _read_version(manifest: bytes) -> str | None:
    try:
        version = json.loads(manifest.decode("utf-8-sig")).get("Version")
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None
    return str(version) if version else None


# --------------------------------------------------------------------------- host


@dataclass(frozen=True, slots=True)
class Host:
    name: str  # “OpenDeck” or “Stream Deck”
    installed: bool
    plugins_dir: Path | None
    install_url: str
    installed_version: str | None = None
    profiles_dir: Path | None = None  # OpenDeck only
    devices: tuple[str, ...] = ()  # OpenDeck: devices already seen (sd-… folders)
    models: Mapping[str, str | None] = field(default_factory=dict)  # OpenDeck: device -> “XL”…
    decks_off: tuple[str, ...] | None = None  # OpenDeck: saved choice, None: never chosen
    # OpenDeck: pages left out per device, as saved; None: never chosen
    pages_off: Mapping[str, tuple[int, ...]] | None = None
    old_plugin: bool = False  # one of OLD_PLUGIN_UUIDS installed (OpenDeck: or used by keys)
    running: bool = False  # OpenDeck only
    removed: bool = False  # OpenDeck: plugin not installed while keys still use it

    @property
    def is_opendeck(self) -> bool:
        return self.name == "OpenDeck"


def detect_host(
    plat: Platform, env: Mapping[str, str] | None = None, home: Path | None = None
) -> Host:
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    if plat.system == "linux":
        config = opendeck.config_dir(env, home)
        od_plugins = opendeck.plugins_dir(env, home)
        profiles = (config / "profiles") if config else None
        devices: tuple[str, ...] = ()
        if profiles is not None and profiles.is_dir():
            devices = tuple(sorted(p.name for p in profiles.iterdir() if p.is_dir()))
        return Host(
            name="OpenDeck",
            installed=opendeck.is_installed(env, home),
            plugins_dir=od_plugins,
            install_url=opendeck.INSTALL_URL,
            installed_version=_installed_version(od_plugins),
            profiles_dir=profiles,
            devices=devices,
            models={d: opendeck.deck_model(od_plugins.parent, d) for d in devices},
            decks_off=opendeck.read_decks_off(od_plugins.parent, PLUGIN_DIR),
            pages_off=opendeck.read_pages_off(od_plugins.parent, PLUGIN_DIR),
            old_plugin=opendeck.needs_migration(od_plugins.parent, OLD_PLUGIN_UUIDS),
            running=opendeck.is_running(),
            removed=not (od_plugins / PLUGIN_DIR).is_dir()
            and opendeck.keys_use(od_plugins.parent, PLUGIN_UUID),
        )
    plugins: Path | None
    if plat.system == "windows":
        appdata = env.get("APPDATA")
        plugins = Path(appdata) / "Elgato" / "StreamDeck" / "Plugins" if appdata else None
        roots = {env.get("ProgramFiles", r"C:\Program Files"), r"C:\Program Files"}
        installed = any(
            (Path(r) / "Elgato" / "StreamDeck" / "StreamDeck.exe").exists() for r in roots
        )
    elif plat.system == "macos":
        plugins = home / "Library" / "Application Support" / "com.elgato.StreamDeck" / "Plugins"
        installed = Path("/Applications/Elgato Stream Deck.app").exists()
    else:
        return Host("Stream Deck", False, None, ELGATO_URL)
    return Host(
        name="Stream Deck",
        installed=installed,
        plugins_dir=plugins,
        install_url=ELGATO_URL,
        installed_version=_installed_version(plugins),
        old_plugin=_has_old_plugin(plugins),
    )


def _has_old_plugin(plugins: Path | None) -> bool:
    return plugins is not None and any(
        (plugins / f"{uuid}.sdPlugin").is_dir() for uuid in OLD_PLUGIN_UUIDS
    )


def _installed_version(plugins: Path | None) -> str | None:
    if plugins is None:
        return None
    try:
        return _read_version((plugins / PLUGIN_DIR / "manifest.json").read_bytes())
    except OSError:
        return None


def profile_missing_devices(host: Host, decks_off: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Chosen OpenDeck devices that do not have a “Blender” profile yet."""
    if host.profiles_dir is None:
        return ()
    return tuple(
        d
        for d in host.devices
        if d not in decks_off and not (host.profiles_dir / d / PROFILE_NAME).exists()
    )


def copied_devices(host: Host, decks_off: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Devices the pages are copied to: the files are XL pages. On the other models, the
    plugin creates each page, adapted to the model, the first time it is shown."""
    return tuple(d for d in profile_missing_devices(host, decks_off) if host.models.get(d) == "XL")


def deck_label(host: Host, device: str) -> str:
    model = host.models.get(device)
    return f"Stream Deck {model} ({device})" if model else device


# --------------------------------------------------------------------------- Rust


def find_cargo(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path | None:
    """`cargo` from the PATH, otherwise rustup's (~/.cargo/bin).

    Launched from the desktop, Blender does not always have the shell's PATH.
    """
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    found = shutil.which("cargo", path=env.get("PATH"))
    if found:
        return Path(found)
    cargo_home = Path(env["CARGO_HOME"]) if env.get("CARGO_HOME") else home / ".cargo"
    for name in ("cargo", "cargo.exe"):
        candidate = cargo_home / "bin" / name
        if candidate.is_file():
            return candidate
    return None


def rustup_command(plat: Platform, installer: Path) -> list[str]:
    """Rust install command (rustup, in the user's folder, without sudo)."""
    if plat.system == "windows":
        return [str(installer), "-y", "--profile", "minimal"]
    return ["sh", str(installer), "-y", "--profile", "minimal"]


def rustup_url(plat: Platform) -> str:
    if plat.system == "windows":
        arch = "aarch64" if plat.machine == "aarch64" else "x86_64"
        return RUSTUP_WINDOWS_URL.format(arch=arch)
    return RUSTUP_UNIX_URL


@dataclass(frozen=True, slots=True)
class Prerequisite:
    """What the build needs from the system and that we do not install ourselves (admin rights)."""

    name: str
    ok: bool
    fix: str  # command or link to follow


def _linux_install_hint(packages: Mapping[str, str], os_release: Path) -> str:
    ids: list[str] = []
    try:
        for line in os_release.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key in ("ID", "ID_LIKE"):
                ids.extend(value.strip('"').split())
    except OSError:
        pass
    for distro_id in ids:
        if distro_id in packages:
            return packages[distro_id]
    return packages["debian"]


def build_prerequisites(
    plat: Platform, os_release: Path = Path("/etc/os-release")
) -> list[Prerequisite]:
    if plat.system == "linux":
        hint = _linux_install_hint(
            {
                "debian": "sudo apt install build-essential pkg-config libxkbcommon-dev",
                "ubuntu": "sudo apt install build-essential pkg-config libxkbcommon-dev",
                "arch": "sudo pacman -S --needed base-devel libxkbcommon",
                "fedora": "sudo dnf install gcc pkgconf-pkg-config libxkbcommon-devel",
                "opensuse": "sudo zypper install gcc pkg-config libxkbcommon-devel",
            },
            os_release,
        )
        return [
            Prerequisite("C compiler (cc)", shutil.which("cc") is not None, hint),
            Prerequisite("libxkbcommon (development)", _pkg_config_has("xkbcommon"), hint),
        ]
    if plat.system == "macos":
        return [
            Prerequisite(
                "Xcode command line tools", _xcode_clt(), "xcode-select --install"
            )
        ]
    if plat.system == "windows":
        return [Prerequisite("Visual Studio Build Tools (C++)", _msvc_installed(), MSVC_URL)]
    return []


def _quiet(argv: list[str]) -> bool:
    try:
        return (
            subprocess.run(
                argv, capture_output=True, timeout=10, check=False, creationflags=_NO_WINDOW
            ).returncode
            == 0
        )  # noqa: S603
    except (OSError, subprocess.TimeoutExpired):
        return False


def _pkg_config_has(lib: str) -> bool:
    return shutil.which("pkg-config") is not None and _quiet(["pkg-config", "--exists", lib])


def _xcode_clt() -> bool:
    return _quiet(["xcode-select", "-p"])


def _msvc_installed() -> bool:
    base = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    vswhere = Path(base) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not vswhere.is_file():
        return False
    try:
        out = subprocess.run(  # noqa: S603 - fixed path, no shell
            [
                str(vswhere),
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-property",
                "installationPath",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(out.stdout.strip())


# Windows: no console flashing on every command run from Blender.
_NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# --------------------------------------------------------------------------- state and plan


@dataclass(frozen=True, slots=True)
class Options:
    online: bool  # bpy.app.online_access: downloads allowed?
    force_build: bool = False  # build even if a prebuilt binary exists
    source_dir: Path | None = None  # local BananaDeck repository (otherwise: GitHub archive)
    install_profile: bool = True
    decks_off: tuple[str, ...] = ()  # OpenDeck devices that must not get the Blender pages
    # OpenDeck: for a device, the page numbers it must not get (see deck_pages.py)
    pages_off: Mapping[str, tuple[int, ...]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Environment:
    platform: Platform
    host: Host
    bundled: PackageInfo | None
    cargo: Path | None
    prerequisites: tuple[Prerequisite, ...]


def detect(env: Mapping[str, str] | None = None, home: Path | None = None) -> Environment:
    plat = current_platform()
    return Environment(
        platform=plat,
        host=detect_host(plat, env, home),
        bundled=read_package(BUNDLED_PACKAGE),
        cargo=find_cargo(env, home),
        prerequisites=tuple(build_prerequisites(plat)),
    )


@dataclass(frozen=True, slots=True)
class Step:
    key: str  # rust | source | build | download | plugin | profile
    title: str
    details: tuple[str, ...]  # what will be done, in plain words (shown before confirmation)
    done: bool = False  # already done: shown, not run


@dataclass(frozen=True, slots=True)
class Plan:
    source: str | None  # SOURCE_* (None: no way to get the plugin)
    steps: tuple[Step, ...]
    blockers: tuple[str, ...]  # to be fixed by the user before starting
    notes: tuple[str, ...] = ()

    @property
    def runnable(self) -> bool:
        return not self.blockers and any(not s.done for s in self.steps)


def make_plan(environment: Environment, options: Options) -> Plan:
    plat, host, bundled = environment.platform, environment.host, environment.bundled
    blockers: list[str] = []
    notes: list[str] = []
    steps: list[Step] = []

    if plat.system not in ("linux", "windows", "macos"):
        return Plan(None, (), (f"Unsupported system: {plat.label}",))
    if not host.installed:
        blockers.append(
            f"{host.name} is not installed: install it first ({host.install_url})"
            + (
                "; its packages also set the udev rules for Stream Deck access"
                if host.is_opendeck
                else ""
            )
        )

    # 1. Where the plugin comes from.
    source: str | None
    if not options.force_build and bundled is not None and bundled.supports(plat):
        source = SOURCE_BUNDLED
    elif not options.force_build and options.online:
        source = SOURCE_RELEASE
    elif options.online or options.source_dir is not None:
        source = SOURCE_BUILD
    else:
        source = None
        blockers.append(
            "No prebuilt plugin for this platform in the extension. Allow online "
            "access (Preferences ▸ System ▸ Network) to download it, or set a "
            "BananaDeck source folder to build it"
        )

    if source == SOURCE_RELEASE:
        steps.append(
            Step(
                "download",
                "Download the prebuilt plugin",
                (
                    f"Latest release of github.com/{REPO}: {PACKAGE_NAME}",
                    f"Binary used: bin/{binary_name(plat)}",
                ),
            )
        )
    elif source == SOURCE_BUILD:
        if environment.cargo is None and not options.online:
            # Reached with a source folder only: nothing may be downloaded.
            blockers.append(
                "Rust is not installed and online access is disabled in Blender: allow it "
                "(Preferences ▸ System ▸ Network), or install Rust yourself (rustup.rs)"
            )
        elif environment.cargo is None:
            steps.append(
                Step(
                    "rust",
                    "Install Rust (rustup)",
                    (
                        f"Downloads the official installer: {rustup_url(plat)}",
                        "Runs: " + " ".join(rustup_command(plat, Path("<installer>"))),
                        "In your user folder (~/.cargo, ~/.rustup), without admin rights",
                        "rustup adds ~/.cargo/bin to the PATH (shell profile files)",
                    ),
                )
            )
        else:
            notes.append(f"Rust already installed: {environment.cargo}")
        for prereq in environment.prerequisites:
            if not prereq.ok:
                blockers.append(f"Build: {prereq.name} missing. To install: {prereq.fix}")
        if options.source_dir is None:
            steps.append(
                Step(
                    "source",
                    "Download the plugin sources",
                    (f"Archive of github.com/{REPO} (main branch)",),
                )
            )
        elif not (options.source_dir / "Cargo.toml").is_file():
            blockers.append(f"Invalid source folder (no Cargo.toml): {options.source_dir}")
        elif is_older(_source_version(options.source_dir), host.installed_version):
            blockers.append(_older_sources(options.source_dir, host))
        steps.append(
            Step(
                "build",
                "Build the plugin (Rust)",
                (
                    "cargo build --release in "
                    + (
                        str(options.source_dir)
                        if options.source_dir
                        else "the downloaded sources"
                    ),
                    "A few minutes the first time (cargo downloads the dependencies)"
                    if options.online
                    else "Online access disabled: cargo only uses the dependencies it "
                    "already has (--offline)",
                ),
            )
        )
    elif source == SOURCE_BUNDLED and bundled is not None:
        notes.append(f"Embedded prebuilt plugin: v{bundled.version} ({binary_name(plat)})")

    # 2. Installing into the host.
    # The other sources only tell their version once downloaded: `_step_plugin` checks it then.
    keep_installed = source == SOURCE_BUNDLED and not is_update(
        bundled.version if bundled else None, host.installed_version
    )
    if keep_installed and bundled is not None and is_older(
        bundled.version, host.installed_version
    ):
        notes.append(
            f"The installed plugin (v{host.installed_version}) is newer than the embedded one "
            f"(v{bundled.version}): it is kept"
        )
    replaces = f"Replaces the installed version (v{host.installed_version})"
    if source == SOURCE_RELEASE:
        replaces += ", only if the release is newer"
    if host.old_plugin and host.is_opendeck and host.running:
        blockers.append(
            "The plugin has a new identifier and your keys must be moved to it: quit OpenDeck "
            "(tray icon), refresh, install, then start OpenDeck again"
        )
    elif host.removed and host.running:
        # OpenDeck erased the plugin's keys in memory when it was removed, and saves each page
        # empty once shown. The files are intact until then: they are read again on a restart.
        blockers.append(
            "The plugin was removed while OpenDeck runs, installing it now would empty your "
            "pages: quit OpenDeck (tray icon), refresh, install, then start OpenDeck again"
        )
    if host.old_plugin and not host.is_opendeck:
        notes.append(
            "The plugin has a new identifier: uninstall the old BlendMyDeck plugin in the "
            "Stream Deck app, its keys are replaced by the profiles of the new one"
        )
    if host.is_opendeck:
        target = host.plugins_dir / PLUGIN_DIR if host.plugins_dir else PLUGIN_DIR
        details = []
        if not keep_installed:
            details.append(f"Copy to {target}")
            if host.installed_version:
                details.append(replaces)
        if host.old_plugin:
            details.append(
                f"Moves your keys and settings from the old plugin to {PLUGIN_UUID}, "
                "with a backup in the OpenDeck folder"
            )
        details.append("Saves a copy of your profiles in the OpenDeck folder first")
        details.append("Asks OpenDeck to reload it, without a restart")
        title = (
            "Move your keys to the installed plugin"
            if keep_installed
            else "Install the plugin into OpenDeck"
        )
    else:
        details = ["Opens the package: the Stream Deck app shows its install window"]
        if host.installed_version:
            details.append(replaces)
        title = "Install the plugin into Stream Deck"
    up_to_date = keep_installed and not (host.is_opendeck and host.old_plugin)
    if up_to_date:
        title = f"Plugin up to date (v{host.installed_version})"
    steps.append(Step("plugin", title, tuple(details), done=up_to_date))

    # 3. “Blender” profile.
    if options.install_profile:
        steps.append(_profile_step(host, options.decks_off, options.pages_off))
    return Plan(source, tuple(steps), tuple(blockers), tuple(notes))


def plugin_update(environment: Environment) -> tuple[str, str] | None:
    """(installed, embedded) versions when the embedded plugin is newer than the installed one.

    That is the state right after Blender updated the add-on: the plugin of the Stream Deck app
    is still the old one until “Install everything” runs.
    """
    bundled, installed = environment.bundled, environment.host.installed_version
    if bundled is None or not bundled.version or not installed:
        return None
    if not is_update(bundled.version, installed):
        return None
    return installed, bundled.version


def _source_version(source_dir: Path) -> str | None:
    """Version of the plugin in a BananaDeck source folder."""
    try:
        return _read_version((source_dir / "plugin" / PLUGIN_DIR / "manifest.json").read_bytes())
    except OSError:
        return None


def _older_sources(source_dir: Path, host: Host) -> str:
    return (
        f"The sources (v{_source_version(source_dir)}) are older than the installed plugin "
        f"(v{host.installed_version}): update them, the installer never goes back to an older "
        "version"
    )


def _profile_step(
    host: Host, decks_off: tuple[str, ...], pages_off: Mapping[str, tuple[int, ...]]
) -> Step:
    title = f"Install the “{PROFILE_NAME}” profile"
    if not host.is_opendeck:
        return Step(
            "profile",
            title,
            (
                "Stream Deck app: the profile of your model (“Blender XL”, “Blender Plus”…) "
                "comes with the plugin",
                "Once the plugin is installed, “Choose decks and pages” in these preferences "
                "chooses the pages of each Stream Deck",
            ),
            done=True,
        )
    if not host.devices:
        return Step(
            "profile",
            title,
            (
                "No Stream Deck known to OpenDeck: plug it in and launch OpenDeck once, "
                "then restart the installation",
            ),
            done=True,
        )
    missing = profile_missing_devices(host, decks_off)
    copied = copied_devices(host, decks_off)
    details = []
    for device in host.devices:
        label = deck_label(host, device)
        if device in decks_off:
            details.append(f"{label}: left alone, as chosen")
        elif device in copied:
            left_out = len(pages_off.get(device, ()))
            what = f"copy without the {left_out} pages left out" if left_out else "copy"
            details.append(f"{label}: {what} to {host.profiles_dir}/{device}/{PROFILE_NAME}/")
        elif device in missing:
            chosen = " chosen" if pages_off.get(device) else ""
            details.append(
                f"{label}: the plugin adds each{chosen} page the first time it is shown"
            )
        else:
            details.append(f"{label}: profile already there, nothing is overwritten")
    if copied:
        details.append("OpenDeck may need to be restarted to show the new profile")
    return Step("profile", title, tuple(details), done=not copied)
