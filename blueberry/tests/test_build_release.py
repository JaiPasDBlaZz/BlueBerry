# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding Blender and the plugin repository with tools/build_release.py (#13)."""

from __future__ import annotations

import importlib.util
import pathlib
import shutil
import sys
import tomllib
from types import ModuleType

import pytest

_SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "tools" / "build_release.py"
_posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="fake executables as shell scripts"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_release", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _exe(path: pathlib.Path) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


@pytest.fixture
def br(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Module isolated from the system: no real location is visible."""
    module = _load()
    monkeypatch.setattr(module, "WINDOWS_BASE", tmp_path / "ProgramFiles")
    monkeypatch.setattr(module, "MACOS_BLENDER", tmp_path / "Blender.app" / "Blender")
    monkeypatch.setattr(module, "SNAP_BLENDER", tmp_path / "snap" / "blender")
    monkeypatch.setattr(module, "OPT_DIR", tmp_path / "opt")
    (tmp_path / "bin").mkdir()
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    for home in ("HOME", "USERPROFILE"):  # POSIX, Windows
        monkeypatch.setenv(home, str(tmp_path / "home"))
    monkeypatch.delenv("BLENDER_BIN", raising=False)
    return module


@_posix_only
def test_blender_bin_has_priority(br: ModuleType, tmp_path: pathlib.Path,
                                  monkeypatch: pytest.MonkeyPatch) -> None:
    _exe(tmp_path / "bin" / "blender")
    custom = _exe(tmp_path / "custom" / "blender")
    monkeypatch.setenv("BLENDER_BIN", str(custom))
    assert br.find_blender()[0] == [str(custom)]


@_posix_only
def test_missing_blender_bin_falls_back_to_path(br: ModuleType, tmp_path: pathlib.Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    on_path = _exe(tmp_path / "bin" / "blender")
    monkeypatch.setenv("BLENDER_BIN", "/nulle/part/blender")
    command, tried = br.find_blender()
    assert command == [str(on_path)]
    assert tried[0] == "BLENDER_BIN=/nulle/part/blender"


def test_windows_picks_newest_version_numerically(br: ModuleType, tmp_path: pathlib.Path) -> None:
    for version in ("4.9", "4.10", "5.3"):
        exe = tmp_path / "ProgramFiles" / f"Blender {version}" / "blender.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("")
    assert br.find_blender()[0] == [str(tmp_path / "ProgramFiles" / "Blender 5.3" / "blender.exe")]


@_posix_only
def test_newest_extracted_archive_is_used(br: ModuleType, tmp_path: pathlib.Path) -> None:
    _exe(tmp_path / "home" / "blender-4.5.10-linux-x64" / "blender")
    newest = _exe(tmp_path / "home" / "Applications" / "blender-5.3.0-linux-x64" / "blender")
    _exe(tmp_path / "opt" / "blender" / "blender")  # no version: never preferred
    assert br.find_blender()[0] == [str(newest)]


@_posix_only
def test_snap_is_found(br: ModuleType, tmp_path: pathlib.Path) -> None:
    snap = _exe(tmp_path / "snap" / "blender")
    assert br.find_blender()[0] == [str(snap)]


@_posix_only
def test_flatpak_is_used_when_installed(br: ModuleType, tmp_path: pathlib.Path) -> None:
    flatpak = _exe(tmp_path / "bin" / "flatpak")  # `flatpak info org.blender.Blender` -> 0
    command = br.find_blender()[0]
    assert command == [str(flatpak), "run", f"--filesystem={br.ROOT}", "org.blender.Blender"]


def test_not_found_lists_every_location(br: ModuleType) -> None:
    command, tried = br.find_blender()
    assert command is None
    assert "blender (PATH)" in tried
    assert "flatpak run org.blender.Blender" in tried
    assert any(entry.endswith(str(pathlib.Path("blender-*/blender"))) for entry in tried)
    assert len(tried) == 8  # Windows, macOS, PATH, Snap, 3 archive patterns, Flatpak


def test_default_rust_package_found_next_to_the_repo(br: ModuleType, tmp_path: pathlib.Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "workspace" / "BlueBerry"
    root.mkdir(parents=True)
    monkeypatch.setattr(br, "ROOT", root)
    assert br.default_rust_package() is None
    old = tmp_path / "workspace" / "BlenderxStreamDeck" / "dist" / br.RUST_PACKAGE_NAME
    old.parent.mkdir(parents=True)
    old.write_bytes(b"")
    assert br.default_rust_package() == old  # only clone present: old local name
    new = tmp_path / "workspace" / "BananaDeck" / "dist" / br.RUST_PACKAGE_NAME
    new.parent.mkdir(parents=True)
    new.write_bytes(b"")
    assert br.default_rust_package() == new


@pytest.mark.parametrize("variant", ["streamdeck", "vanilla"])
def test_stage_keeps_only_the_variant(br: ModuleType, tmp_path: pathlib.Path, variant: str) -> None:
    package = tmp_path / br.RUST_PACKAGE_NAME
    package.write_bytes(b"plugin")
    target = tmp_path / "staged"
    full = variant == "streamdeck"
    br.stage(variant, target, [package] if full else [])
    assert (target / "bridge" / "engine.py").is_file()
    assert not (target / "tests").exists()
    assert (target / "streamdeck").exists() == full
    assert (target / "streamdeck" / br.RUST_PACKAGE_NAME).is_file() == full
    manifest = tomllib.loads((target / "blender_manifest.toml").read_text(encoding="utf-8"))
    source = tomllib.loads((br.PACKAGE / "blender_manifest.toml").read_text(encoding="utf-8"))
    assert manifest["version"] == source["version"]
    assert manifest["id"] == ("bananadeck" if full else "blueberry")  # two extensions
    assert ("clipboard" in manifest["permissions"]) == full
    assert manifest["name"] == ("BananaDeck" if full else "BlueBerry")
    assert ("Stream Deck" in str(manifest)) == full


def test_vanilla_manifest_fails_if_a_line_disappears(br: ModuleType) -> None:
    with pytest.raises(SystemExit, match="tagline"):
        br._vanilla_manifest('id = "x"\nname = "x"\n')


def test_both_variants_share_the_same_core(br: ModuleType, tmp_path: pathlib.Path) -> None:
    """A change to the bridge reaches both variants: one source, no copied code."""
    zips = {}
    for variant in ("vanilla", "streamdeck"):
        br.stage(variant, tmp_path / variant)
        zips[variant] = pathlib.Path(
            shutil.make_archive(str(tmp_path / f"{variant}-zip"), "zip", tmp_path / variant)
        )
    assert br.core_differences(zips["vanilla"], zips["streamdeck"]) == []

    # The check does see a core file that differs, or that only one variant has.
    (tmp_path / "vanilla" / "bridge" / "engine.py").write_text("changed")
    (tmp_path / "vanilla" / "only_here.py").write_text("")
    drifted = shutil.make_archive(str(tmp_path / "drifted"), "zip", tmp_path / "vanilla")
    assert br.core_differences(pathlib.Path(drifted), zips["streamdeck"]) == [
        "bridge/engine.py",
        "only_here.py",
    ]


def _plugin(path: pathlib.Path, version: str) -> pathlib.Path:
    import json
    import zipfile

    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "jaipasdblazz.banana-deck.sdPlugin/manifest.json", json.dumps({"Version": version})
        )
    return path


def test_plugin_version_is_read_from_the_package(br: ModuleType, tmp_path: pathlib.Path) -> None:
    assert br.plugin_version(_plugin(tmp_path / "p.streamDeckPlugin", "0.2.0.0")) == "0.2.0.0"
    assert br.plugin_version(tmp_path / "missing.streamDeckPlugin") is None


@pytest.mark.parametrize(
    ("addon", "plugin", "same"),
    [
        ("0.1.0", "0.1.0.0", True),
        ("0.1.0", "0.1.0", True),
        ("0.2.0", "0.1.0.0", False),
        ("0.1.0", "0.1.0.1", False),
        ("0.10.0", "0.1.0.0", False),
        ("0.1.0", None, False),
    ],
)
def test_addon_and_plugin_versions_must_match(
    br: ModuleType, addon: str, plugin: str | None, same: bool
) -> None:
    assert br.same_version(addon, plugin) is same


def test_install_link_names_the_repository(br: ModuleType) -> None:
    link = br.install_link("BananaDeck-addon-0.2.0.zip", "5.0.0")
    assert link == "BananaDeck-addon-0.2.0.zip?repository=.%2Findex.json&blender_version_min=5.0.0"
