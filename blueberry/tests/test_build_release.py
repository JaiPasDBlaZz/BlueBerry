# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding Blender and staging the sources with tools/build_release.py."""

from __future__ import annotations

import importlib.util
import pathlib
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


@_posix_only
def test_flatpak_sees_the_repository_it_is_asked_for(
    br: ModuleType, tmp_path: pathlib.Path
) -> None:
    flatpak = _exe(tmp_path / "bin" / "flatpak")
    other = tmp_path / "other"
    assert br.find_blender(other)[0] == [
        str(flatpak), "run", f"--filesystem={other}", "org.blender.Blender",
    ]


def test_stage_copies_the_bridge_without_its_tests(br: ModuleType, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "staged"
    br.stage(target)
    assert (target / "bridge" / "engine.py").is_file()
    assert not (target / "tests").exists()
    assert not list(target.rglob("__pycache__"))
    manifest = tomllib.loads((target / "blender_manifest.toml").read_text(encoding="utf-8"))
    assert manifest["id"] == "blueberry" and manifest["name"] == "BlueBerry"
    assert manifest["version"] == br.version()
    assert sorted(manifest["permissions"]) == ["files", "network"]


def test_versions_agree(br: ModuleType) -> None:
    """The manifest holds the version; pyproject.toml repeats it for the tools."""
    project = tomllib.loads((br.ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == br.version()


def test_install_link_names_the_repository(br: ModuleType) -> None:
    link = br.install_link("BlueBerry-0.2.0.zip", "5.0.0")
    assert link == "BlueBerry-0.2.0.zip?repository=.%2Findex.json&blender_version_min=5.0.0"
