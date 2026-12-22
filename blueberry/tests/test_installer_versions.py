# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""The installer never replaces the plugin by an older version (installer/plan.py)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from blueberry.core import versions
from blueberry.streamdeck import opendeck
from blueberry.streamdeck.installer import plan as p
from blueberry.streamdeck.installer import run as r
from blueberry.tests.test_installer import LINUX, PD, WINDOWS, _env, _host, _package


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ("0.1.0", "0.1.1"),
        ("0.9.0", "0.10.0"),  # a text comparison says the opposite
        ("0.1.0.0", "0.2.0"),
        ("0.1.0.0", "0.1.0.1"),
        ("v0.1.0", "1.0"),
        ("0.2.0-beta.1", "0.2.0"),
        ("0.2.0-beta.2", "0.2.0-beta.10"),
        ("0.2.0-1", "0.2.0-alpha"),
        ("0.2.0-alpha", "0.2.0-alpha.1"),
    ],
)
def test_versions_are_ordered(older: str, newer: str) -> None:
    assert p.is_update(newer, older) and not p.is_update(older, newer)
    assert p.is_older(older, newer) and not p.is_older(newer, older)


@pytest.mark.parametrize("same", ["0.1.0", "0.1.0.0", "0.1", "v0.1.0", "0.1.0+build.7"])
def test_equal_versions_are_up_to_date(same: str) -> None:
    assert not p.is_update(same, "0.1.0.0")
    assert not p.is_older(same, "0.1.0.0")


@pytest.mark.parametrize("bad", ["", "latest", "1.x", "1..2", "-1", "1.0-", "0.1.0 beta", None])
def test_unreadable_versions(bad: str | None) -> None:
    assert versions.parse_version(bad) is None
    assert not p.is_update(bad, "0.1.0"), "never replaces a plugin"
    assert p.is_update(bad, None), "nothing installed: nothing to protect"
    assert not p.is_older(bad, "0.1.0") and not p.is_older("0.1.0", bad)
    if bad is not None:
        assert p.is_update("0.1.0", bad), "damaged manifest: repaired"


@pytest.mark.parametrize(
    ("installed", "up_to_date"),
    [(None, False), ("0.1.9.0", False), ("0.2.0.0", True), ("0.10.0.0", True), ("odd", False)],
)
def test_plan_only_offers_a_newer_plugin(
    tmp_path: Path, installed: str | None, up_to_date: bool
) -> None:
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin", version="0.2.0.0"))
    plan = p.make_plan(_env(_host(tmp_path, version=installed), bundled), p.Options(online=True))
    plugin = next(s for s in plan.steps if s.key == "plugin")
    assert plugin.done is up_to_date
    assert any("is kept" in n for n in plan.notes) is (installed == "0.10.0.0")


def _install(
    tmp_path: Path, host: p.Host, source: str, version: str, plat: p.Platform = LINUX
) -> r.RunContext:
    """Run the plugin step alone, with a package whose version the plan did not know."""
    plan = p.Plan(source, (p.Step("plugin", "", ()),), ())
    ctx = r.RunContext(_env(host, plat=plat), p.Options(online=True), plan, tmp_path, print)
    ctx.package = _package(tmp_path / "new.streamDeckPlugin", version=version)
    r.run_step(plan.steps[0], ctx)
    return ctx


def _installed(host: p.Host) -> str | None:
    return p._installed_version(host.plugins_dir)


def _with_plugin(tmp_path: Path, version: str) -> p.Host:
    host = _host(tmp_path, version=version)
    assert host.plugins_dir is not None
    (host.plugins_dir / PD).mkdir(parents=True)
    (host.plugins_dir / PD / "manifest.json").write_text(json.dumps({"Version": version}))
    return host


@pytest.mark.parametrize(
    ("source", "version", "expected"),
    [
        (p.SOURCE_RELEASE, "0.1.0.0", "0.2.0.0"),
        (p.SOURCE_RELEASE, "0.3.0.0", "0.3.0.0"),
        (p.SOURCE_BUILD, "0.1.0.0", "0.2.0.0"),
        (p.SOURCE_BUILD, "0.3.0.0", "0.3.0.0"),
    ],
)
def test_version_is_checked_again_at_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str, version: str, expected: str
) -> None:
    monkeypatch.setattr(opendeck, "reload_plugin", lambda _id: True)
    host = _with_plugin(tmp_path, "0.2.0.0")
    ctx = _install(tmp_path, host, source, version)
    assert _installed(host) == expected
    assert any("kept" in r for r in ctx.result) is (expected == "0.2.0.0")


def test_same_version_is_reinstalled_only_when_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(opendeck, "reload_plugin", lambda _id: True)
    host = _with_plugin(tmp_path, "0.2.0.0")
    binary = host.plugins_dir / PD / "bin" / "banana-deck-linux-x86_64"
    _install(tmp_path, host, p.SOURCE_RELEASE, "0.2.0.0")
    assert not binary.exists()
    _install(tmp_path, host, p.SOURCE_BUILD, "0.2.0.0")
    assert binary.exists()


def test_elgato_app_is_not_given_an_older_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Path] = []
    monkeypatch.setattr(r, "open_with_default_app", opened.append)
    host = p.Host("Stream Deck", True, tmp_path / "Plugins", p.ELGATO_URL, "0.2.0.0")
    _install(tmp_path, host, p.SOURCE_RELEASE, "0.1.0.0", WINDOWS)
    assert not opened
    _install(tmp_path, host, p.SOURCE_RELEASE, "0.3.0.0", WINDOWS)
    assert len(opened) == 1


def test_older_sources_are_refused_before_the_build(tmp_path: Path) -> None:
    sources = tmp_path / "BananaDeck"
    (sources / "plugin" / PD).mkdir(parents=True)
    (sources / "Cargo.toml").write_text("[package]")
    (sources / "plugin" / PD / "manifest.json").write_text('{"Version": "0.1.0.0"}')
    environment = _env(_host(tmp_path, version="0.2.0.0"), cargo=tmp_path / "no-cargo")
    options = p.Options(online=False, force_build=True, source_dir=sources)
    plan = p.make_plan(environment, options)
    assert any("older" in b for b in plan.blockers)
    ctx = r.RunContext(environment, options, plan, tmp_path, print)
    r.prepare(ctx)
    with pytest.raises(RuntimeError, match="older"):
        r.run_step(next(s for s in plan.steps if s.key == "build"), ctx)


def test_migration_keeps_a_newer_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The keys of the old identifier still have to move, without going back a version."""
    monkeypatch.setattr(opendeck, "reload_plugin", lambda _id: True)
    monkeypatch.setattr(opendeck, "is_running", lambda: False)
    host = replace(_with_plugin(tmp_path, "0.2.0.0"), old_plugin=True)
    page = host.profiles_dir / "sd-A" / "page.json"
    page.write_text(f'{{"plugin": "{p.OLD_PLUGIN_UUIDS[0]}.sdPlugin"}}')
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin", version="0.1.0.0"))
    step = p.make_plan(_env(host, bundled), p.Options(online=False)).steps[0]
    assert not step.done and "Move your keys" in step.title
    _install(tmp_path, host, p.SOURCE_BUNDLED, "0.1.0.0")
    assert _installed(host) == "0.2.0.0"
    assert PD in page.read_text()


@pytest.mark.parametrize(
    ("installed", "expected"),
    [(None, None), ("0.1.0.0", ("0.1.0.0", "0.2.0.0")), ("0.2.0.0", None), ("0.3.0.0", None)],
)
def test_plugin_update_after_the_addon_was_updated(
    tmp_path: Path, installed: str | None, expected: tuple[str, str] | None
) -> None:
    bundled = p.read_package(_package(tmp_path / "b.streamDeckPlugin", version="0.2.0.0"))
    host = _host(tmp_path, version=installed)
    assert p.plugin_update(_env(host, bundled)) == expected
    assert p.plugin_update(_env(host)) is None
