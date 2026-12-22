# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Full install of the native plugin (installer/plan.py, run.py). No bpy, network or real host."""

from __future__ import annotations

import io
import json
import stat
import sys
import tarfile
import threading
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from blueberry.streamdeck import opendeck
from blueberry.streamdeck.installer import plan as p
from blueberry.streamdeck.installer import run as r

LINUX = p.Platform("linux", "x86_64")
WINDOWS = p.Platform("windows", "x86_64")
MACOS = p.Platform("macos", "aarch64")
PD = p.PLUGIN_DIR


def _package(
    path: Path,
    binaries: tuple[str, ...] = ("banana-deck-linux-x86_64",),
    version: str = "0.1.0.0",
) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{PD}/manifest.json", json.dumps({"Version": version}))
        archive.writestr(f"{PD}/profiles/opendeck/Blender/0 Object.json", "{}")
        archive.writestr(f"{PD}/profiles/opendeck/Blender/2 Sculpt.json", "{}")
        for name in binaries:
            info = zipfile.ZipInfo(f"{PD}/bin/{name}")
            info.external_attr = 0o100755 << 16
            archive.writestr(info, "ELF")
    return path


def _host(
    tmp_path: Path,
    devices: tuple[str, ...] = ("sd-A",),
    installed: bool = True,
    version: str | None = None,
) -> p.Host:
    config = tmp_path / "opendeck"
    for device in devices:
        (config / "profiles" / device).mkdir(parents=True)
    return p.Host(
        name="OpenDeck",
        installed=installed,
        plugins_dir=config / "plugins",
        install_url=opendeck.INSTALL_URL,
        installed_version=version,
        profiles_dir=config / "profiles",
        devices=devices,
        models=dict.fromkeys(devices, "XL"),
    )


def _env(
    host: p.Host,
    bundled: p.PackageInfo | None = None,
    cargo: Path | None = None,
    prereqs: tuple[p.Prerequisite, ...] = (),
    plat: p.Platform = LINUX,
) -> p.Environment:
    return p.Environment(plat, host, bundled, cargo, prereqs)


@pytest.mark.parametrize(
    ("plat", "name"),
    [
        (LINUX, "banana-deck-linux-x86_64"),
        (p.Platform("linux", "aarch64"), "banana-deck-linux-aarch64"),
        (WINDOWS, "banana-deck.exe"),
        (MACOS, "banana-deck-macos"),
        (p.Platform("macos", "x86_64"), "banana-deck-macos"),
    ],
)
def test_binary_name_matches_manifest_codepaths(plat: p.Platform, name: str) -> None:
    assert p.binary_name(plat) == name


def test_read_package(tmp_path: Path) -> None:
    info = p.read_package(
        _package(
            tmp_path / "x.streamDeckPlugin", ("banana-deck.exe", "banana-deck-linux-x86_64")
        )
    )
    assert info is not None
    assert info.version == "0.1.0.0"
    assert info.supports(LINUX) and info.supports(WINDOWS) and not info.supports(MACOS)
    assert info.has_opendeck_profile and not info.has_elgato_profile
    assert p.read_package(tmp_path / "absent") is None


def test_plan_bundled_offline_no_download(tmp_path: Path) -> None:
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin"))
    plan = p.make_plan(_env(_host(tmp_path), bundled), p.Options(online=False))
    assert plan.source == p.SOURCE_BUNDLED
    assert [s.key for s in plan.steps] == ["plugin", "profile"]
    assert plan.runnable and not plan.blockers


def test_plan_up_to_date_nothing_to_do(tmp_path: Path) -> None:
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin"))
    host = _host(tmp_path, version="0.1.0.0")
    (host.profiles_dir / "sd-A" / "Blender").mkdir()
    plan = p.make_plan(_env(host, bundled), p.Options(online=True))
    assert all(s.done for s in plan.steps)
    assert not plan.runnable


def test_plan_release_when_bundle_lacks_platform(tmp_path: Path) -> None:
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin", ("banana-deck.exe",)))
    plan = p.make_plan(_env(_host(tmp_path), bundled), p.Options(online=True))
    assert plan.source == p.SOURCE_RELEASE
    assert [s.key for s in plan.steps] == ["download", "plugin", "profile"]


def test_plan_offline_without_binary_is_blocked(tmp_path: Path) -> None:
    plan = p.make_plan(_env(_host(tmp_path)), p.Options(online=False))
    assert plan.source is None and plan.blockers and not plan.runnable


def test_plan_build_installs_rust_when_missing(tmp_path: Path) -> None:
    plan = p.make_plan(_env(_host(tmp_path)), p.Options(online=True, force_build=True))
    assert plan.source == p.SOURCE_BUILD
    assert [s.key for s in plan.steps] == ["rust", "source", "build", "plugin", "profile"]
    rust = plan.steps[0]
    assert any("sh.rustup.rs" in d for d in rust.details)  # says where the installer comes from


def test_plan_build_from_local_sources_with_cargo(tmp_path: Path) -> None:
    src = tmp_path / "BananaDeck"
    src.mkdir()
    (src / "Cargo.toml").write_text("[package]")
    plan = p.make_plan(
        _env(_host(tmp_path), cargo=Path("/usr/bin/cargo")),
        p.Options(online=False, force_build=True, source_dir=src),
    )
    assert [s.key for s in plan.steps] == ["build", "plugin", "profile"]
    assert plan.runnable


def test_plan_offline_never_downloads_rust(tmp_path: Path) -> None:
    """“Allow Online Access” off, a source folder, no Rust: rustup must not be downloaded."""
    src = tmp_path / "BananaDeck"
    src.mkdir()
    (src / "Cargo.toml").write_text("[package]")
    plan = p.make_plan(
        _env(_host(tmp_path)), p.Options(online=False, force_build=True, source_dir=src)
    )
    assert "rust" not in [s.key for s in plan.steps]
    assert any("online access" in b for b in plan.blockers)
    assert not plan.runnable


def test_plan_build_missing_prerequisite_blocks_with_fix(tmp_path: Path) -> None:
    prereq = p.Prerequisite("libxkbcommon", False, "sudo pacman -S libxkbcommon")
    plan = p.make_plan(
        _env(_host(tmp_path), cargo=Path("cargo"), prereqs=(prereq,)),
        p.Options(online=True, force_build=True),
    )
    assert any("pacman" in b for b in plan.blockers)


def test_plan_host_missing_blocks(tmp_path: Path) -> None:
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin"))
    plan = p.make_plan(_env(_host(tmp_path, installed=False), bundled), p.Options(online=True))
    assert plan.blockers and "OpenDeck" in plan.blockers[0]


def test_plan_profile_skips_devices_that_have_one(tmp_path: Path) -> None:
    host = _host(tmp_path, devices=("sd-A", "sd-B"))
    (host.profiles_dir / "sd-B" / "Blender").mkdir()
    assert p.profile_missing_devices(host) == ("sd-A",)
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin"))
    profile = p.make_plan(_env(host, bundled), p.Options(online=False)).steps[-1]
    assert not profile.done
    assert any("sd-B" in d and "nothing is overwritten" in d for d in profile.details)


def test_decks_left_alone_get_no_page(tmp_path: Path) -> None:
    host = replace(
        _host(tmp_path, devices=("sd-A", "sd-B", "sd-C")),
        models={"sd-A": "XL", "sd-B": "XL", "sd-C": "Plus"},
    )
    off = ("sd-B",)
    assert p.copied_devices(host, off) == ("sd-A",), "XL pages only on an XL"
    options = p.Options(online=False, decks_off=off)
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin"))
    plan = p.make_plan(_env(host, bundled), options)
    details = plan.steps[-1].details
    assert "Stream Deck XL (sd-B): left alone, as chosen" in details
    assert any("sd-C" in d and "first time it is shown" in d for d in details)
    source = host.plugins_dir / PD / "profiles" / "opendeck" / "Blender"
    source.mkdir(parents=True)
    (source / "0 Object.json").write_text("{}")
    r.run_step(plan.steps[-1], r.RunContext(_env(host), options, plan, tmp_path, print))
    assert [d.parent.name for d in host.profiles_dir.glob("*/Blender")] == ["sd-A"]


def test_pages_left_out_are_not_copied(tmp_path: Path) -> None:
    host = replace(
        _host(tmp_path, devices=("sd-A", "sd-B", "sd-C")),
        models={"sd-A": "XL", "sd-B": "XL", "sd-C": "XL"},
    )
    options = p.Options(online=False, pages_off={"sd-A": (2,), "sd-C": (0, 2)})
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin"))
    plan = p.make_plan(_env(host, bundled), options)
    details = plan.steps[-1].details
    assert any("sd-A" in d and "without the 1 pages left out" in d for d in details)
    source = host.plugins_dir / PD / "profiles" / "opendeck" / "Blender"
    source.mkdir(parents=True)
    for name in ("0 Object", "2 Sculpt"):
        (source / f"{name}.json").write_text("{}")
    r.run_step(plan.steps[-1], r.RunContext(_env(host), options, plan, tmp_path, print))
    found = {
        d.parent.name: sorted(f.stem for f in d.glob("*.json"))
        for d in host.profiles_dir.glob("*/Blender")
    }
    assert found == {"sd-A": ["0 Object"], "sd-B": ["0 Object", "2 Sculpt"]}, "sd-C: no page"


def test_pages_off_is_written_before_the_plugin_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _host(tmp_path, devices=("sd-A",))
    config = host.plugins_dir.parent
    seen = []
    monkeypatch.setattr(
        opendeck, "reload_plugin", lambda _: seen.append(opendeck.read_pages_off(config, PD))
    )
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin"))
    options = p.Options(online=False, pages_off={"sd-A": (9, 3)})
    plan = p.make_plan(_env(host, bundled), options)
    ctx = r.RunContext(_env(host, bundled), options, plan, tmp_path, print)
    ctx.package = tmp_path / "b.streamDeckPlugin"
    r.run_step(next(s for s in plan.steps if s.key == "plugin"), ctx)
    assert seen == [{"sd-A": (3, 9)}]
    assert opendeck.read_pages_off(tmp_path / "nothing", PD) is None


def test_decks_off_is_written_before_the_plugin_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _host(tmp_path, devices=("sd-A", "sd-B"))
    config = host.plugins_dir.parent
    seen = []
    monkeypatch.setattr(
        opendeck, "reload_plugin", lambda _: seen.append(opendeck.read_decks_off(config, PD))
    )
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin"))
    options = p.Options(online=False, decks_off=("sd-B",))
    plan = p.make_plan(_env(host, bundled), options)
    ctx = r.RunContext(_env(host, bundled), options, plan, tmp_path, print)
    ctx.package = tmp_path / "b.streamDeckPlugin"
    r.run_step(next(s for s in plan.steps if s.key == "plugin"), ctx)
    assert seen == [("sd-B",)]


def test_decks_off_keeps_the_other_settings(tmp_path: Path) -> None:
    assert opendeck.read_decks_off(tmp_path, PD) is None
    path = tmp_path / "settings" / f"{PD}.json"
    path.parent.mkdir()
    path.write_text('{"follow": false}')
    opendeck.write_decks_off(tmp_path, PD, ("sd-A",))
    assert json.loads(path.read_text()) == {"follow": False, "decks_off": ["sd-A"]}
    opendeck.write_decks_off(tmp_path, PD, ())
    assert opendeck.read_decks_off(tmp_path, PD) == ()


def test_deck_model_from_its_pages(tmp_path: Path) -> None:
    for device, keys, sliders in (("xl", 32, 0), ("plus", 8, 4), ("odd", 3, 0)):
        page = tmp_path / "profiles" / device / "Default.json"
        page.parent.mkdir(parents=True)
        page.write_text(json.dumps({"keys": [None] * keys, "sliders": [None] * sliders}))
    models = [opendeck.deck_model(tmp_path, d) for d in ("xl", "plus", "odd", "none")]
    assert models == ["XL", "Plus", None, None]


def test_plan_profile_no_device_yet(tmp_path: Path) -> None:
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin"))
    profile = p.make_plan(
        _env(_host(tmp_path, devices=()), bundled), p.Options(online=False)
    ).steps[-1]
    assert profile.done and "plug it in" in profile.details[0]


def test_plan_elgato_opens_package(tmp_path: Path) -> None:
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin", ("banana-deck.exe",)))
    host = p.Host("Stream Deck", True, tmp_path / "Plugins", p.ELGATO_URL)
    plan = p.make_plan(_env(host, bundled, plat=WINDOWS), p.Options(online=False))
    assert plan.source == p.SOURCE_BUNDLED
    assert "Stream Deck" in plan.steps[0].title
    assert plan.steps[-1].done  # Elgato profile: nothing to do on our side


def test_detect_host_linux_lists_devices(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".config" / "opendeck" / "profiles" / "sd-CL28").mkdir(parents=True)
    (home / ".config" / "opendeck" / "profiles" / "sd-CL28.json").write_text("{}")
    host = p.detect_host(LINUX, {}, home)
    assert host.is_opendeck and host.installed
    assert host.devices == ("sd-CL28",)


def test_find_cargo_falls_back_to_rustup_home(tmp_path: Path) -> None:
    cargo = tmp_path / ".cargo" / "bin" / "cargo"
    cargo.parent.mkdir(parents=True)
    cargo.write_text("")
    assert p.find_cargo({"PATH": ""}, tmp_path) == cargo
    assert p.find_cargo({"PATH": ""}, tmp_path / "vide") is None


def test_rustup_command_user_level() -> None:
    script = Path("/w/r.sh")
    assert p.rustup_command(LINUX, script) == [
        "sh",
        str(script),
        "-y",
        "--profile",
        "minimal",
    ]
    assert p.rustup_command(WINDOWS, Path("r.exe"))[0] == "r.exe"
    assert "x86_64-pc-windows-msvc" in p.rustup_url(WINDOWS)


def test_linux_hint_follows_distro(tmp_path: Path) -> None:
    os_release = tmp_path / "os-release"
    os_release.write_text('ID=cachyos\nID_LIKE="arch"\n')
    prereqs = p.build_prerequisites(LINUX, os_release)
    assert all("pacman" in x.fix for x in prereqs)


def test_assemble_then_install_in_opendeck_is_executable(tmp_path: Path) -> None:
    plugin_src = tmp_path / "src" / PD
    (plugin_src / "imgs").mkdir(parents=True)
    (plugin_src / "manifest.json").write_text(json.dumps({"Version": "0.2.0.0"}))
    (plugin_src / "imgs" / "icon.png").write_bytes(b"png")
    (plugin_src / "logs").mkdir()
    (plugin_src / "logs" / "banana-deck.log").write_text("old log")
    binary = tmp_path / "banana-deck"
    binary.write_bytes(b"ELF")
    work = tmp_path / "work"
    work.mkdir()
    package = r.assemble_package(plugin_src, binary, LINUX, work)
    info = p.read_package(package)
    assert info is not None and info.version == "0.2.0.0" and info.supports(LINUX)
    with zipfile.ZipFile(package) as archive:
        assert not any("/logs/" in n for n in archive.namelist())

    plugins = tmp_path / "opendeck" / "plugins"
    target = opendeck.install_plugin(package, plugins, PD)
    exe = target / "bin" / "banana-deck-linux-x86_64"
    assert exe.is_file()
    if sys.platform != "win32":  # no executable bit on Windows, where OpenDeck is not used
        assert exe.stat().st_mode & stat.S_IXUSR


def test_install_profile_never_overwrites(tmp_path: Path) -> None:
    source = tmp_path / "plugin" / "profiles" / "opendeck" / "Blender"
    source.mkdir(parents=True)
    (source / "0 Object.json").write_text('{"keys": []}')
    profiles = tmp_path / "profiles"
    (profiles / "sd-A").mkdir(parents=True)
    (profiles / "sd-B" / "Blender").mkdir(parents=True)
    (profiles / "sd-B" / "Blender" / "0 Object.json").write_text("perso")
    done = r.install_opendeck_profile(source, profiles, ("sd-A", "sd-B", "../evil"))
    assert done == ["sd-A"]
    assert (profiles / "sd-A" / "Blender" / "0 Object.json").read_text() == '{"keys": []}'
    assert (profiles / "sd-B" / "Blender" / "0 Object.json").read_text() == "perso"
    assert not [x for x in (profiles / "sd-A").iterdir() if x.name.startswith(".bcb")]


def test_safe_extract_tar_rejects_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        data = b"x"
        info = tarfile.TarInfo("../evil")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with pytest.raises(tarfile.TarError):
        r.safe_extract_tar(archive, tmp_path / "out")


def test_safe_extract_tar_returns_root(tmp_path: Path) -> None:
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        data = b"[package]"
        info = tarfile.TarInfo("BananaDeck-main/Cargo.toml")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    assert r.safe_extract_tar(archive, tmp_path / "out").name == "BananaDeck-main"


def test_run_steps_bundled_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = _package(tmp_path / "b.streamDeckPlugin")
    monkeypatch.setattr(p, "BUNDLED_PACKAGE", package)
    monkeypatch.setattr(opendeck, "reload_plugin", lambda _id: True)
    host = _host(tmp_path)
    environment = _env(host, p.read_package(package))
    plan = p.make_plan(environment, p.Options(online=False))
    lines: list[str] = []
    ctx = r.RunContext(environment, p.Options(online=False), plan, tmp_path, lines.append)
    r.prepare(ctx)
    for step in plan.steps:
        if not step.done:
            r.run_step(step, ctx)
    assert (host.plugins_dir / PD / "bin" / "banana-deck-linux-x86_64").is_file()
    assert (host.profiles_dir / "sd-A" / "Blender" / "2 Sculpt.json").is_file()
    assert any("loaded in OpenDeck" in r for r in ctx.result)


@pytest.mark.parametrize("old", p.OLD_PLUGIN_UUIDS)
@pytest.mark.parametrize("uninstalled", [False, True])
def test_old_identifier_is_migrated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uninstalled: bool, old: str
) -> None:
    package = _package(tmp_path / "b.streamDeckPlugin")
    monkeypatch.setattr(p, "BUNDLED_PACKAGE", package)
    monkeypatch.setattr(opendeck, "reload_plugin", lambda _id: False)
    monkeypatch.setattr(opendeck, "is_running", lambda: False)
    home = tmp_path / "home"
    config = home / ".config" / "opendeck"
    page = config / "profiles" / "sd-A" / "Blender" / "0 Object.json"
    page.parent.mkdir(parents=True)
    page.write_text(f'{{"uuid": "{old}.mode", "plugin": "{old}.sdPlugin", "label": "mine"}}')
    (config / "settings").mkdir()
    (config / "settings" / f"{old}.sdPlugin.json").write_text('{"follow": true}')
    if not uninstalled:  # otherwise: removed in OpenDeck, keys still point to it
        (config / "plugins" / f"{old}.sdPlugin").mkdir(parents=True)

    host = p.detect_host(LINUX, {}, home)
    assert host.old_plugin
    environment = _env(host, p.read_package(package))
    options = p.Options(online=False)
    plan = p.make_plan(environment, options)
    ctx = r.RunContext(environment, options, plan, tmp_path, print)
    r.prepare(ctx)
    for step in plan.steps:
        if not step.done:
            r.run_step(step, ctx)

    assert json.loads(page.read_text()) == {
        "uuid": f"{p.PLUGIN_UUID}.mode",
        "plugin": PD,
        "label": "mine",
    }
    assert (config / "settings" / f"{PD}.json").read_text() == '{"follow": true}'
    assert [x.name for x in (config / "plugins").iterdir()] == [PD]
    (backup,) = config.glob("bananadeck-migration-*")
    assert old in (backup / "profiles" / "sd-A" / "Blender" / "0 Object.json").read_text()
    assert (backup / f"{old}.sdPlugin").is_dir() is not uninstalled
    assert not p.detect_host(LINUX, {}, home).old_plugin


def test_both_old_identifiers_are_migrated_at_once(tmp_path: Path) -> None:
    latest, oldest = p.OLD_PLUGIN_UUIDS
    page = tmp_path / "profiles" / "sd-A" / "Blender" / "0 Object.json"
    page.parent.mkdir(parents=True)
    page.write_text(f'["{latest}.mode", "{oldest}.mode"]')
    (tmp_path / "settings").mkdir()
    for uuid in p.OLD_PLUGIN_UUIDS:
        (tmp_path / "plugins" / f"{uuid}.sdPlugin").mkdir(parents=True)
        (tmp_path / "settings" / f"{uuid}.sdPlugin.json").write_text(uuid)

    backup = opendeck.migrate_plugin(tmp_path, p.OLD_PLUGIN_UUIDS, p.PLUGIN_UUID)
    assert backup is not None
    assert json.loads(page.read_text()) == [f"{p.PLUGIN_UUID}.mode"] * 2
    assert [x.name for x in (tmp_path / "settings").iterdir()] == [f"{PD}.json"]
    assert (tmp_path / "settings" / f"{PD}.json").read_text() == latest
    assert not list((tmp_path / "plugins").iterdir())
    assert not opendeck.needs_migration(tmp_path, p.OLD_PLUGIN_UUIDS)


def test_choices_made_with_the_old_plugin_are_kept(tmp_path: Path) -> None:
    config = tmp_path / ".config" / "opendeck"
    old, new = (config / "settings" / f"{uuid}.sdPlugin.json"
                for uuid in (p.OLD_PLUGIN_UUIDS[0], p.PLUGIN_UUID))
    old.parent.mkdir(parents=True)
    old.write_text('{"decks_off": ["sd-A"], "pages_off": {"sd-B": [14]}, "url": "mine"}')
    (config / "plugins" / f"{p.OLD_PLUGIN_UUIDS[0]}.sdPlugin").mkdir(parents=True)

    host = p.detect_host(LINUX, {}, tmp_path)
    assert (host.decks_off, host.pages_off) == (("sd-A",), {"sd-B": (14,)})
    # A choice changed before the installation: the other settings follow.
    opendeck.write_decks_off(config, PD, ())
    opendeck.migrate_plugin(config, p.OLD_PLUGIN_UUIDS, p.PLUGIN_UUID)
    assert not old.exists()
    assert json.loads(new.read_text()) == {
        "decks_off": [], "pages_off": {"sd-B": [14]}, "url": "mine",
    }


def test_migration_waits_for_opendeck_to_quit(tmp_path: Path) -> None:
    host = replace(_host(tmp_path), old_plugin=True, running=True)
    plan = p.make_plan(_env(host), p.Options(online=True))
    assert any("quit OpenDeck" in b for b in plan.blockers)


def test_removed_plugin_waits_for_opendeck_to_quit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / ".config" / "opendeck"
    page = config / "profiles" / "sd-A" / "Blender" / "0 Object.json"
    page.parent.mkdir(parents=True)
    page.write_text(f'{{"plugin": "{PD}"}}')
    monkeypatch.setattr(opendeck, "is_running", lambda: True)

    def blocked() -> bool:
        plan = p.make_plan(_env(p.detect_host(LINUX, {}, tmp_path)), p.Options(online=True))
        return any("would empty your pages" in b for b in plan.blockers)

    assert blocked()
    (config / "plugins" / PD).mkdir(parents=True)
    assert not blocked(), "normal update, plugin still installed"
    (config / "plugins" / PD).rmdir()
    monkeypatch.setattr(opendeck, "is_running", lambda: False)
    assert not blocked(), "OpenDeck stopped"


def test_profiles_are_saved_before_an_install(tmp_path: Path) -> None:
    assert opendeck.backup_profiles(tmp_path) is None
    page = tmp_path / "profiles" / "sd-A" / "Blender" / "0 Object.json"
    page.parent.mkdir(parents=True)
    page.write_text("mine")
    folder = tmp_path / "bananadeck-backups"
    for day in range(1, 8):
        (folder / f"202001{day:02}-000000").mkdir(parents=True)
    saved = opendeck.backup_profiles(tmp_path)
    assert saved is not None
    assert (saved / "sd-A" / "Blender" / "0 Object.json").read_text() == "mine"
    assert len(list(folder.iterdir())) == 5


def test_run_step_cancelled(tmp_path: Path) -> None:
    host = _host(tmp_path)
    environment = _env(host)
    plan = p.make_plan(environment, p.Options(online=True))
    cancel = threading.Event()
    cancel.set()
    ctx = r.RunContext(environment, p.Options(online=True), plan, tmp_path, print, cancel)
    with pytest.raises(r.Cancelled):
        r.run_step(plan.steps[0], ctx)


@pytest.mark.skipif(sys.platform == "win32", reason="fake binaries in sh")
def test_run_command_streams_and_fails(tmp_path: Path) -> None:
    lines: list[str] = []
    ctx = r.RunContext(
        _env(_host(tmp_path)), p.Options(online=False), p.Plan(None, (), ()), tmp_path, lines.append
    )
    with pytest.raises(RuntimeError, match="failed \\(3\\)"):
        r._run(["sh", "-c", "echo hello; exit 3"], tmp_path, ctx)
    assert "hello" in lines


@pytest.mark.skipif(sys.platform == "win32", reason="fake binaries in sh")
def test_build_step_with_local_sources(tmp_path: Path) -> None:
    src = tmp_path / "BananaDeck"
    plugin = src / "plugin" / PD
    plugin.mkdir(parents=True)
    (src / "Cargo.toml").write_text("[package]")
    (src / "Cargo.lock").write_text("")
    (plugin / "manifest.json").write_text(json.dumps({"Version": "0.3.0.0"}))
    cargo = tmp_path / "cargo"  # fake cargo: checks --locked and produces the binary
    cargo.write_text(
        '#!/bin/sh\necho "cargo $*"\n[ "$3" = "--locked" ] || exit 9\n'
        "mkdir -p target/release && printf ELF > target/release/banana-deck\n"
    )
    cargo.chmod(0o755)
    environment = _env(_host(tmp_path), cargo=cargo)
    options = p.Options(online=False, force_build=True, source_dir=src)
    plan = p.make_plan(environment, options)
    work = tmp_path / "work"
    work.mkdir()
    lines: list[str] = []
    ctx = r.RunContext(environment, options, plan, work, lines.append)
    r.prepare(ctx)
    r.run_step(next(s for s in plan.steps if s.key == "build"), ctx)
    assert ctx.package is not None
    info = p.read_package(ctx.package)
    assert info is not None and info.version == "0.3.0.0" and info.supports(LINUX)
    assert "cargo build --release --locked --offline" in lines  # Options(online=False)


def test_removed_plugin_is_not_installed_if_opendeck_was_started_since(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plan was made with OpenDeck closed; the user opened it before clicking Install."""
    package = _package(tmp_path / "b.streamDeckPlugin")
    monkeypatch.setattr(p, "BUNDLED_PACKAGE", package)
    monkeypatch.setattr(opendeck, "is_running", lambda: False)
    home = tmp_path / "home"
    config = home / ".config" / "opendeck"
    page = config / "profiles" / "sd-A" / "Blender" / "0 Object.json"
    page.parent.mkdir(parents=True)
    page.write_text(f'{{"plugin": "{PD}"}}')
    environment = _env(p.detect_host(LINUX, {}, home), p.read_package(package))
    assert environment.host.removed
    options = p.Options(online=False)
    plan = p.make_plan(environment, options)
    ctx = r.RunContext(environment, options, plan, tmp_path, print)
    r.prepare(ctx)
    monkeypatch.setattr(opendeck, "is_running", lambda: True)
    with pytest.raises(RuntimeError, match="quit OpenDeck"):
        for step in plan.steps:
            if not step.done:
                r.run_step(step, ctx)
    assert not (config / "plugins" / PD).exists()
    assert not list(config.glob("bananadeck-*"))
