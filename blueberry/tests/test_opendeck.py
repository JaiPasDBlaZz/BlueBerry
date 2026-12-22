# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Installing the Stream Deck plugin into OpenDeck (Linux, #10). No bpy or real OpenDeck."""

from __future__ import annotations

import json
import subprocess
import zipfile
from pathlib import Path

import pytest

from blueberry.streamdeck import opendeck

PLUGIN = "jaipasdblazz.banana-deck.sdPlugin"


def _bundle(path: Path, version: str = "0.4.0.0", extra: dict[str, str] | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{PLUGIN}/manifest.json", json.dumps({"Version": version}))
        archive.writestr(f"{PLUGIN}/bin/plugin.js", "// bundle")
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return path


def test_config_dirs_native_xdg_then_flatpak(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert opendeck.config_dirs({}, home) == [
        home / ".config" / "opendeck",
        home / ".var" / "app" / "me.amankhanna.opendeck" / "config" / "opendeck",
    ]
    assert opendeck.config_dirs({"XDG_CONFIG_HOME": str(tmp_path / "xdg")}, home)[0] == (
        tmp_path / "xdg" / "opendeck"
    )


def test_config_dir_prefers_native_and_finds_flatpak(tmp_path: Path) -> None:
    home = tmp_path / "home"
    native, flatpak = opendeck.config_dirs({}, home)
    assert opendeck.config_dir({}, home) is None
    flatpak.mkdir(parents=True)
    assert opendeck.config_dir({}, home) == flatpak
    assert opendeck.plugins_dir({}, home) == flatpak / "plugins"
    native.mkdir(parents=True)
    assert opendeck.config_dir({}, home) == native


def test_is_installed_by_path_or_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    monkeypatch.setattr(opendeck.shutil, "which", lambda name: None)
    assert not opendeck.is_installed({}, home)
    (home / ".config" / "opendeck").mkdir(parents=True)
    assert opendeck.is_installed({}, home)
    monkeypatch.setattr(opendeck.shutil, "which", lambda name: "/usr/bin/opendeck")
    assert opendeck.is_installed({}, tmp_path / "elsewhere")


def test_install_then_update_replaces_the_folder(tmp_path: Path) -> None:
    plugins = tmp_path / "opendeck" / "plugins"
    target = opendeck.install_plugin(_bundle(tmp_path / "v1.zip", "0.3.0.0"), plugins, PLUGIN)
    assert target == plugins / PLUGIN
    (target / "logs").mkdir()  # leftover from an old version: must not survive
    opendeck.install_plugin(_bundle(tmp_path / "v2.zip", "0.4.0.0"), plugins, PLUGIN)
    assert json.loads((target / "manifest.json").read_text())["Version"] == "0.4.0.0"
    assert not (target / "logs").exists()
    # Nothing left behind: no staging folder, no old version.
    assert sorted(p.name for p in plugins.parent.iterdir()) == ["plugins"]
    assert [p.name for p in plugins.iterdir()] == [PLUGIN]


@pytest.mark.parametrize(
    "extra",
    [{"../evil.txt": "x"}, {"other.sdPlugin/manifest.json": "{}"}, {f"{PLUGIN}/../x": "x"}],
)
def test_install_rejects_unexpected_entries(tmp_path: Path, extra: dict[str, str]) -> None:
    plugins = tmp_path / "plugins"
    with pytest.raises(ValueError):
        opendeck.install_plugin(_bundle(tmp_path / "b.zip", extra=extra), plugins, PLUGIN)
    assert not (plugins / PLUGIN).exists()


def test_install_requires_a_manifest(tmp_path: Path) -> None:
    bundle = tmp_path / "b.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(f"{PLUGIN}/bin/plugin.js", "")
    with pytest.raises(ValueError):
        opendeck.install_plugin(bundle, tmp_path / "plugins", PLUGIN)


def _completed(code: int) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess([], code, b"", b"")


def test_reload_uses_busctl_without_launching_opendeck(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def record(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(cmd)
        return _completed(0)

    monkeypatch.setattr(opendeck.subprocess, "run", record)
    assert opendeck.reload_plugin(PLUGIN)
    assert calls == [[
        "busctl", "--user", "--", "call", "me.amankhanna.opendeck.SingleInstance",
        "/me/amankhanna/opendeck/SingleInstance", "org.SingleInstance.DBus", "ExecuteCallback",
        "ass", "3", "opendeck", "--reload-plugin", PLUGIN, "/",
    ]]


def test_reload_falls_back_to_gdbus_then_reports_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_busctl(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        if cmd[0] == "busctl":
            raise FileNotFoundError("busctl")
        return _completed(0)

    monkeypatch.setattr(opendeck.subprocess, "run", no_busctl)
    assert opendeck.reload_plugin(PLUGIN)
    monkeypatch.setattr(opendeck.subprocess, "run", lambda cmd, **kw: _completed(1))
    assert not opendeck.reload_plugin(PLUGIN)  # OpenDeck is not running


def test_failed_update_puts_the_old_plugin_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugins = tmp_path / "opendeck" / "plugins"
    target = opendeck.install_plugin(_bundle(tmp_path / "v1.zip", "0.3.0.0"), plugins, PLUGIN)
    rename = Path.rename
    failed: list[Path] = []

    def fail_once(self: Path, to: Path) -> Path:
        if Path(to) == target and not failed:
            failed.append(self)
            raise OSError("locked")
        return rename(self, to)

    monkeypatch.setattr(Path, "rename", fail_once)
    with pytest.raises(OSError, match="locked"):
        opendeck.install_plugin(_bundle(tmp_path / "v2.zip", "0.4.0.0"), plugins, PLUGIN)
    assert json.loads((target / "manifest.json").read_text())["Version"] == "0.3.0.0"
