# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs the plan made by plan.py: one function per step and their building blocks.

NEVER imports bpy.

Cancelling leaves either nothing or everything: each step prepares its files aside and checks
`RunContext.check` until the plugin is swapped in. From there on (`RunContext.committed`) the few
file copies left are finished instead of being interrupted.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from .. import opendeck
from . import plan as planning
from .plan import (
    _NO_WINDOW,
    OLD_PLUGIN_UUIDS,
    PACKAGE_NAME,
    PLUGIN_DIR,
    PLUGIN_UUID,
    PROFILE_IN_PLUGIN,
    PROFILE_NAME,
    RELEASE_API,
    SOURCE_BUILD,
    SOURCE_BUNDLED,
    SOURCE_URL,
    Environment,
    Options,
    Plan,
    Platform,
    Step,
    _older_sources,
    _quiet,
    _source_version,
    binary_name,
    copied_devices,
    find_cargo,
    is_older,
    is_update,
    read_package,
    rustup_command,
    rustup_url,
)

_HTTP_TIMEOUT = 30.0
_T = TypeVar("_T")
_POLL = 0.1  # how often a download or a command looks at the Cancel button
_USER_AGENT = "bananadeck-installer"


class Cancelled(Exception):
    pass


@dataclass
class RunContext:
    """What the steps need while running (in the worker thread)."""

    environment: Environment
    options: Options
    plan: Plan
    workdir: Path
    log: Callable[[str], None]
    cancel: threading.Event = field(default_factory=threading.Event)
    package: Path | None = None  # .streamDeckPlugin package ready to install
    source_dir: Path | None = None
    cargo: Path | None = None
    result: list[str] = field(default_factory=list)  # final messages for the user
    committed: bool = False  # plugin swapped in: too late to cancel, the rest is finished

    def check(self) -> None:
        """Called between two pieces of work: stops here if the user clicked Cancel."""
        if self.cancel.is_set() and not self.committed:
            raise Cancelled


def run_step(step: Step, ctx: RunContext) -> None:
    ctx.check()
    handler = _HANDLERS[step.key]
    handler(ctx)


def prepare(ctx: RunContext) -> None:
    """Starting values depending on the chosen source (before the first step)."""
    ctx.cargo = ctx.environment.cargo
    ctx.source_dir = ctx.options.source_dir
    if ctx.plan.source == SOURCE_BUNDLED:
        ctx.package = planning.BUNDLED_PACKAGE


def _step_rust(ctx: RunContext) -> None:
    plat = ctx.environment.platform
    name = "rustup-init.exe" if plat.system == "windows" else "rustup-init.sh"
    installer = ctx.workdir / name
    ctx.log(f"Downloading {rustup_url(plat)}")
    _download(rustup_url(plat), installer, ctx)
    if plat.system != "windows":
        installer.chmod(0o755)
    homes = _rust_homes()
    fresh = not any(h.exists() for h in homes)
    toolchains = _toolchains(homes[1])
    try:
        _run(rustup_command(plat, installer), ctx.workdir, ctx)
    except (Cancelled, RuntimeError):
        ctx.log("Removing the unfinished Rust installation")
        _undo_rust(homes, fresh, toolchains)
        raise
    cargo = find_cargo()
    if cargo is None:
        raise RuntimeError("Rust installed but cargo not found (~/.cargo/bin)")
    ctx.cargo = cargo
    ctx.result.append(f"Rust installed ({cargo})")


def _rust_homes() -> tuple[Path, Path]:
    """Folders rustup installs into: CARGO_HOME and RUSTUP_HOME."""
    home = Path.home()
    cargo, rustup = os.environ.get("CARGO_HOME"), os.environ.get("RUSTUP_HOME")
    return Path(cargo or home / ".cargo"), Path(rustup or home / ".rustup")


def _toolchains(rustup_home: Path) -> set[Path]:
    folder = rustup_home / "toolchains"
    return set(folder.iterdir()) if folder.is_dir() else set()


def _undo_rust(homes: tuple[Path, Path], fresh: bool, toolchains: set[Path]) -> None:
    """Remove what an interrupted rustup left: a `cargo` without its toolchain would make the
    next installation believe that Rust is there.

    `fresh`: neither folder existed before, rustup removes them itself (and its PATH lines).
    Otherwise only the toolchains that were not there before are removed.
    """
    cargo_home, rustup_home = homes
    suffix = ".exe" if sys.platform == "win32" else ""
    rustup = cargo_home / "bin" / f"rustup{suffix}"
    if fresh and rustup.is_file():
        _quiet([str(rustup), "self", "uninstall", "-y"])
    for toolchain in _toolchains(rustup_home) - toolchains:
        shutil.rmtree(toolchain, ignore_errors=True)
    # The step only runs when there was no cargo: this one comes from it.
    (cargo_home / "bin" / f"cargo{suffix}").unlink(missing_ok=True)


def _step_source(ctx: RunContext) -> None:
    archive = ctx.workdir / "bananadeck-src.tar.gz"
    ctx.log(f"Downloading {SOURCE_URL}")
    _download(SOURCE_URL, archive, ctx)
    dest = ctx.workdir / "src"
    ctx.source_dir = safe_extract_tar(archive, dest, ctx.check)


def _step_build(ctx: RunContext) -> None:
    if ctx.cargo is None or ctx.source_dir is None:
        raise RuntimeError("cannot build: cargo or sources missing")
    if is_older(_source_version(ctx.source_dir), ctx.environment.host.installed_version):
        raise RuntimeError(_older_sources(ctx.source_dir, ctx.environment.host))
    plat = ctx.environment.platform
    argv = [str(ctx.cargo), "build", "--release"]
    if (ctx.source_dir / "Cargo.lock").is_file():
        argv.append("--locked")
    if not ctx.options.online:
        argv.append("--offline")  # “Allow Online Access” is off: cargo must not download
    # The target/ folder stays in the sources: rebuilding is then fast.
    _run(argv, ctx.source_dir, ctx, extra_path=ctx.cargo.parent)
    exe = "banana-deck.exe" if plat.system == "windows" else "banana-deck"
    binary = ctx.source_dir / "target" / "release" / exe
    if not binary.is_file():
        raise RuntimeError(f"binary not found after the build: {binary}")
    ctx.package = assemble_package(
        ctx.source_dir / "plugin" / PLUGIN_DIR, binary, plat, ctx.workdir, ctx.check
    )
    ctx.log(f"Package assembled: {ctx.package.name}")


def _step_download(ctx: RunContext) -> None:
    ctx.log(f"Looking up the latest release: {RELEASE_API}")
    release = json.loads(_fetch(RELEASE_API, ctx))
    url = next(
        (
            a.get("browser_download_url")
            for a in release.get("assets", [])
            if a.get("name") == PACKAGE_NAME
        ),
        None,
    )
    if not url:
        raise RuntimeError(
            f"Release {release.get('tag_name', '?')} does not contain {PACKAGE_NAME}. "
            "Check “Build from source” to build it here"
        )
    package = ctx.workdir / PACKAGE_NAME
    ctx.log(f"Downloading {release.get('tag_name', '')}: {url}")
    _download(url, package, ctx)
    info = read_package(package)
    plat = ctx.environment.platform
    if info is None or not info.supports(plat):
        raise RuntimeError(
            f"No {binary_name(plat)} binary in the release. "
            "Check “Build from source” to build it here"
        )
    ctx.package = package


def _step_plugin(ctx: RunContext) -> None:
    if ctx.package is None:
        raise RuntimeError("no plugin package to install")
    host = ctx.environment.host
    info = read_package(ctx.package)
    version = f"v{info.version}" if info and info.version else ""
    candidate = info.version if info else None
    if ctx.plan.source == SOURCE_BUILD:  # rebuilding the same version is the point
        keep = is_older(candidate, host.installed_version)
    else:
        keep = not is_update(candidate, host.installed_version)
    if keep:
        ctx.result.append(
            f"Plugin v{host.installed_version} kept: {version or 'the package'} is not newer"
        )
        if not (host.is_opendeck and host.old_plugin):
            return
    if host.is_opendeck:
        if host.plugins_dir is None:
            raise RuntimeError("OpenDeck plugins folder not found")
        # Checked again: OpenDeck may have been started since the plan was shown.
        if (host.old_plugin or host.removed) and opendeck.is_running():
            raise RuntimeError("quit OpenDeck first: your pages would be lost")
        saved = opendeck.backup_profiles(host.plugins_dir.parent, ctx.check)
        if saved is not None:
            ctx.log(f"Profiles saved: {saved}")
        if keep:
            ctx.check()
        else:
            target = opendeck.install_plugin(ctx.package, host.plugins_dir, PLUGIN_DIR, ctx.check)
            ctx.log(f"Plugin copied: {target}")
        ctx.committed = True
        if host.old_plugin:
            backup = opendeck.migrate_plugin(
                host.plugins_dir.parent, OLD_PLUGIN_UUIDS, PLUGIN_UUID
            )
            if backup is not None:
                ctx.result.append(f"Keys and settings moved (backup: {backup})")
        # Before the plugin starts: it shows its pages as soon as Blender answers.
        if ctx.options.decks_off or host.decks_off is not None:
            opendeck.write_decks_off(
                host.plugins_dir.parent, PLUGIN_DIR, ctx.options.decks_off
            )
        if ctx.options.pages_off or host.pages_off is not None:
            opendeck.write_pages_off(
                host.plugins_dir.parent, PLUGIN_DIR, ctx.options.pages_off
            )
        reloaded = opendeck.reload_plugin(PLUGIN_DIR)
        if keep:
            return
        if reloaded:
            ctx.result.append(f"Plugin {version} installed and loaded in OpenDeck")
        else:
            ctx.result.append(f"Plugin {version} installed: (re)start OpenDeck to load it")
        return
    ctx.check()
    open_with_default_app(ctx.package)
    ctx.committed = True
    ctx.result.append(f"Plugin {version}: confirm the installation in the Stream Deck app")


def _step_profile(ctx: RunContext) -> None:
    host = ctx.environment.host
    if not host.is_opendeck or host.profiles_dir is None or host.plugins_dir is None:
        return
    source = host.plugins_dir / PLUGIN_DIR / Path(*PROFILE_IN_PLUGIN.parts)
    devices = copied_devices(host, ctx.options.decks_off)
    installed = install_opendeck_profile(
        source, host.profiles_dir, devices, ctx.check, ctx.options.pages_off
    )
    for device in installed:
        ctx.log(f"“{PROFILE_NAME}” profile copied for {device}")
    if installed:
        ctx.result.append(
            f"“{PROFILE_NAME}” profile installed ({len(installed)} device(s)): "
            "restart OpenDeck if it does not show it"
        )


_HANDLERS: dict[str, Callable[[RunContext], None]] = {
    "rust": _step_rust,
    "source": _step_source,
    "build": _step_build,
    "download": _step_download,
    "plugin": _step_plugin,
    "profile": _step_profile,
}


# --------------------------------------------------------------------------- building blocks


def install_opendeck_profile(
    source: Path,
    profiles_dir: Path,
    devices: tuple[str, ...],
    check: Callable[[], None] = lambda: None,
    pages_off: Mapping[str, tuple[int, ...]] | None = None,
) -> list[str]:
    """Copy the profile pages into `<profiles>/<device>/Blender/`, without overwriting anything.

    Returns the devices for which the profile was copied. `check` may raise to cancel: every
    device is prepared first, so that they all get the profile or none does. `pages_off`: for a
    device, the page numbers that are not copied.
    """
    pages = sorted(source.glob("*.json"))
    if not pages:
        raise RuntimeError(f"profile missing from the plugin: {source}")
    staged: dict[str, Path] = {}
    try:
        for device in devices:
            if not _safe_segment(device) or (profiles_dir / device / PROFILE_NAME).exists():
                continue
            off = set((pages_off or {}).get(device, ()))
            wanted = [page for page in pages if _page_number(page) not in off]
            if not wanted:
                continue
            staging = Path(tempfile.mkdtemp(prefix=".bcb-profile-", dir=profiles_dir / device))
            staged[device] = staging
            for page in wanted:
                check()
                shutil.copy2(page, staging / page.name)
        check()
        for device, staging in staged.items():
            # OpenDeck never sees a half-copied profile
            staging.rename(profiles_dir / device / PROFILE_NAME)
    finally:
        for staging in staged.values():
            shutil.rmtree(staging, ignore_errors=True)
    return list(staged)


def _page_number(page: Path) -> int | None:
    """Number of a page file `<N> <name>.json`."""
    found = re.match(r"\d{1,4}", page.stem)
    return int(found[0]) if found else None


def _safe_segment(name: str) -> bool:
    return bool(name) and name not in (".", "..") and not any(c in name for c in "/\\\0")


def assemble_package(
    plugin_src: Path,
    binary: Path,
    plat: Platform,
    workdir: Path,
    check: Callable[[], None] = lambda: None,
) -> Path:
    """Build a `.streamDeckPlugin` from the plugin folder and a compiled binary."""
    if not (plugin_src / "manifest.json").is_file():
        raise RuntimeError(f"invalid plugin folder: {plugin_src}")
    package = workdir / PACKAGE_NAME
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(plugin_src.rglob("*")):
            check()
            rel = path.relative_to(plugin_src)
            if not path.is_file() or rel.parts[0] in ("logs", "bin"):
                continue
            archive.write(path, f"{PLUGIN_DIR}/{rel.as_posix()}")
        info = zipfile.ZipInfo(f"{PLUGIN_DIR}/bin/{binary_name(plat)}")
        info.external_attr = 0o100755 << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(info, binary.read_bytes())
    return package


def safe_extract_tar(
    archive: Path, dest: Path, check: Callable[[], None] = lambda: None
) -> Path:
    """Extract the GitHub archive (one root folder) and return that folder.

    Extracted in place, over the previous sources, to keep their `target/`: a cancelled
    extraction is harmless, the next installation extracts everything again.
    """

    def members(tar: tarfile.TarFile) -> Iterator[tarfile.TarInfo]:
        for member in tar:
            check()
            yield member

    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        # "data" refuses absolute links, `..`, special files
        tar.extractall(dest, members(tar), filter="data")
    roots = [p for p in dest.iterdir() if p.is_dir()]
    if len(roots) != 1 or not (roots[0] / "Cargo.toml").is_file():
        raise RuntimeError("unexpected source archive (no Cargo.toml)")
    return roots[0]


def open_with_default_app(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606 - plugin package
    else:
        subprocess.Popen(["open", str(path)])  # noqa: S603, S607 - macOS


def _interruptible(work: Callable[[], _T], ctx: RunContext) -> _T:
    """Run a blocking network call in its own thread, to leave it as soon as the user cancels.

    Connecting or waiting for data can block for `_HTTP_TIMEOUT`, and a timed-out read cannot be
    resumed: a shorter timeout would break slow connections. The abandoned thread ends by itself.
    """
    outcome: list[_T] = []
    errors: list[BaseException] = []

    def target() -> None:
        try:
            outcome.append(work())
        except BaseException as exc:  # noqa: BLE001 - raised again in the calling thread
            errors.append(exc)

    thread = threading.Thread(target=target, daemon=True, name="bcb-download")
    thread.start()
    while thread.is_alive():
        ctx.check()
        thread.join(_POLL)
    ctx.check()
    if errors:
        raise errors[0]
    return outcome[0]


def _fetch(url: str, ctx: RunContext) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310 - fixed https URLs

    def work() -> bytes:
        with urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT) as response:  # noqa: S310
            data: bytes = response.read()
        return data

    return _interruptible(work, ctx)


def _download(url: str, dest: Path, ctx: RunContext) -> None:
    """Download to `dest`, which only appears once complete."""
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})  # noqa: S310

    def work() -> Path:
        # A name of its own: a cancelled download may still be ending when the next one starts.
        handle, name = tempfile.mkstemp(prefix=f".{dest.name}-", suffix=".part", dir=dest.parent)
        partial = Path(name)
        try:
            with (
                os.fdopen(handle, "wb") as out,
                urllib.request.urlopen(request, timeout=_HTTP_TIMEOUT) as response,  # noqa: S310
            ):
                while chunk := response.read(1 << 16):
                    ctx.check()
                    out.write(chunk)
            ctx.check()
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        return partial

    _interruptible(work, ctx).replace(dest)


def _run(argv: list[str], cwd: Path, ctx: RunContext, extra_path: Path | None = None) -> None:
    """Run a command (never a shell), copy its output into the log, cancellable.

    The output is read in another thread: a command can stay silent for minutes (linking).
    """
    ctx.log("$ " + " ".join(argv))
    env = dict(os.environ)
    if extra_path is not None:
        env["PATH"] = f"{extra_path}{os.pathsep}{env.get('PATH', '')}"
    process = subprocess.Popen(  # noqa: S603 - arguments built here, no shell
        argv,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        errors="replace",
        creationflags=_NO_WINDOW,
        start_new_session=sys.platform != "win32",  # its own group, see _kill_tree
    )

    def pump() -> None:
        assert process.stdout is not None
        with process.stdout:
            for line in process.stdout:
                if line.strip():
                    ctx.log(line.rstrip())

    reader = threading.Thread(target=pump, daemon=True, name="bcb-command-output")
    reader.start()
    try:
        while True:
            ctx.check()
            try:
                code = process.wait(_POLL)
                break
            except subprocess.TimeoutExpired:
                continue
    except Cancelled:
        _kill_tree(process)
        raise
    reader.join(5.0)  # the last lines; a process left in the background may keep the pipe open
    if code != 0:
        raise RuntimeError(f"failed ({code}): {' '.join(argv)}")


def _kill_tree(process: subprocess.Popen[str]) -> None:
    """Kill a command and its children: cargo runs rustc, the rustup script runs curl."""
    if sys.platform == "win32":
        _quiet(["taskkill", "/F", "/T", "/PID", str(process.pid)])
        process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(5.0)
    except subprocess.TimeoutExpired:
        pass
