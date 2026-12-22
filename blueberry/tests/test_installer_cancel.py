# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cancelling “Install everything”: quick, and nothing is left half installed (no bpy)."""

from __future__ import annotations

import json
import os
import socket
import sys
import tarfile
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from blueberry.streamdeck import opendeck
from blueberry.streamdeck.installer import plan as p
from blueberry.streamdeck.installer import run as r
from blueberry.tests.test_installer import PD, _env, _host, _package

QUICK = 3.0  # seconds, far below the network timeout and the fake commands
needs_sh = pytest.mark.skipif(sys.platform == "win32", reason="fake binaries in sh")


def _ctx(tmp_path: Path, host: p.Host | None = None, source: str | None = None) -> r.RunContext:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    plan = p.Plan(source, (), ())
    environment = _env(host or _host(tmp_path))
    return r.RunContext(environment, p.Options(online=True), plan, work, lambda _line: None)


def _step(key: str) -> p.Step:
    return p.Step(key, "", ())


class _CancelAt(threading.Event):
    """Cancel button clicked at the nth check: goes through every point of a step."""

    def __init__(self, count: int) -> None:
        super().__init__()
        self.left = count

    def is_set(self) -> bool:
        self.left -= 1
        return self.left < 0


def _files(root: Path) -> dict[str, bytes]:
    return {
        str(f.relative_to(root)): f.read_bytes() for f in sorted(root.rglob("*")) if f.is_file()
    }


def _cancel_soon(ctx: r.RunContext) -> None:
    threading.Timer(0.3, ctx.cancel.set).start()


# --------------------------------------------------------------------------- network


@pytest.fixture(params=["", "HTTP/1.0 200 OK\r\nContent-Length: 1000000\r\n\r\npartial"])
def stalled_url(request: pytest.FixtureRequest) -> Iterator[str]:
    """A server that accepts, sends nothing or the start of a file, then goes silent."""
    server = socket.create_server(("127.0.0.1", 0))
    clients = []

    def serve() -> None:
        try:
            while True:
                client, _ = server.accept()
                clients.append(client)
                client.recv(4096)
                client.sendall(request.param.encode())
        except OSError:
            return

    threading.Thread(target=serve, daemon=True).start()
    yield f"http://127.0.0.1:{server.getsockname()[1]}/file"
    for client in clients:
        client.close()
    server.close()


def test_cancel_during_a_stalled_download(tmp_path: Path, stalled_url: str) -> None:
    ctx = _ctx(tmp_path)
    _cancel_soon(ctx)
    started = time.monotonic()
    with pytest.raises(r.Cancelled):
        r._download(stalled_url, ctx.workdir / "file", ctx)
    assert time.monotonic() - started < QUICK
    assert not (ctx.workdir / "file").exists()


def test_cancel_during_a_stalled_request(tmp_path: Path, stalled_url: str) -> None:
    ctx = _ctx(tmp_path)
    _cancel_soon(ctx)
    started = time.monotonic()
    with pytest.raises(r.Cancelled):
        r._fetch(stalled_url, ctx)
    assert time.monotonic() - started < QUICK


def test_download_is_complete_or_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "source"
    source.write_bytes(b"x" * 300_000)
    ctx = _ctx(tmp_path)
    r._download(source.as_uri(), ctx.workdir / "file", ctx)
    assert _files(ctx.workdir) == {"file": source.read_bytes()}

    def broken(*_args: object, **_kwargs: object) -> None:
        raise OSError("network down")

    monkeypatch.setattr(r.urllib.request, "urlopen", broken)
    with pytest.raises(OSError, match="network down"):
        r._download("https://example.invalid", ctx.workdir / "other", ctx)
    assert list(_files(ctx.workdir)) == ["file"]


# --------------------------------------------------------------------------- commands


@needs_sh
def test_cancel_kills_a_silent_command_and_its_children(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    pid_file = tmp_path / "pid"
    _cancel_soon(ctx)
    started = time.monotonic()
    with pytest.raises(r.Cancelled):
        r._run(["sh", "-c", f"sleep 60 & echo $! > '{pid_file}'; wait"], tmp_path, ctx)
    assert time.monotonic() - started < QUICK
    child = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        if sys.platform == "linux":  # killed, but nobody may read its status in a container
            stat = Path(f"/proc/{child}/stat")
            if stat.exists() and stat.read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return
        time.sleep(0.05)
    pytest.fail("the child process survived")


_FAKE_RUSTUP = """#!/bin/sh
mkdir -p "$CARGO_HOME/bin" "$RUSTUP_HOME/toolchains/stable"
echo cargo > "$CARGO_HOME/bin/cargo"
printf '#!/bin/sh\\necho "$*" > "{log}"\\nrm -r "$RUSTUP_HOME"\\n' > "$CARGO_HOME/bin/rustup"
chmod +x "$CARGO_HOME/bin/cargo" "$CARGO_HOME/bin/rustup"
{end}
"""


@needs_sh
@pytest.mark.parametrize("end", ["sleep 60", "exit 1"])
@pytest.mark.parametrize("fresh", [True, False])
def test_interrupted_rust_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, end: str, fresh: bool
) -> None:
    """Otherwise the next installation would find a cargo that cannot build."""
    log = tmp_path / "uninstall.log"
    cargo_home, rustup_home = tmp_path / "cargo", tmp_path / "rustup"
    monkeypatch.setenv("CARGO_HOME", str(cargo_home))
    monkeypatch.setenv("RUSTUP_HOME", str(rustup_home))
    if not fresh:  # already there without cargo: not ours
        (cargo_home / "registry").mkdir(parents=True)
        (rustup_home / "toolchains" / "mine").mkdir(parents=True)
    script = _FAKE_RUSTUP.format(log=log, end=end)
    monkeypatch.setattr(r, "_download", lambda _url, dest, _ctx: dest.write_text(script))
    ctx = _ctx(tmp_path)
    if end != "exit 1":
        _cancel_soon(ctx)
    with pytest.raises(RuntimeError if end == "exit 1" else r.Cancelled):
        r.run_step(_step("rust"), ctx)
    assert not (cargo_home / "bin" / "cargo").exists()
    if fresh:
        assert log.read_text().strip() == "self uninstall -y"
        assert not rustup_home.exists()
    else:
        assert not log.exists()
        assert (cargo_home / "registry").is_dir()
        assert [t.name for t in (rustup_home / "toolchains").iterdir()] == ["mine"]


# --------------------------------------------------------------------------- files


def test_cancel_while_extracting_the_sources(tmp_path: Path) -> None:
    root = tmp_path / "BananaDeck-main"
    root.mkdir()
    (root / "Cargo.toml").write_text("[package]")
    (root / "main.rs").write_text("fn main() {}")
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(root, root.name)
    ctx = replace(_ctx(tmp_path), cancel=_CancelAt(2))
    with pytest.raises(r.Cancelled):
        r.safe_extract_tar(archive, tmp_path / "out", ctx.check)
    # Extracted again in full by the next installation.
    assert len(_files(r.safe_extract_tar(archive, tmp_path / "out"))) == 2


def test_cancel_anywhere_in_the_install_is_all_or_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Click Cancel at each check in turn: either the old state, or everything installed."""
    monkeypatch.setattr(opendeck, "reload_plugin", lambda _id: True)
    package = _package(tmp_path / "b.streamDeckPlugin", version="0.2.0.0")
    cancelled = 0
    for count in range(100):
        root = tmp_path / str(count)
        host = _host(root, devices=("sd-A", "sd-B"), version="0.1.0.0")
        config = host.plugins_dir.parent
        (host.profiles_dir / "sd-A" / "Default.json").write_text("mine")
        (host.plugins_dir / PD).mkdir(parents=True)
        (host.plugins_dir / PD / "manifest.json").write_text(json.dumps({"Version": "0.1.0.0"}))
        before = _files(config)
        ctx = replace(_ctx(root, host, p.SOURCE_BUNDLED), package=package, cancel=_CancelAt(count))
        try:
            for key in ("plugin", "profile"):
                r.run_step(_step(key), ctx)
        except r.Cancelled:
            cancelled += 1
            after = _files(config)
            backups = {f for f in after if f.startswith("bananadeck-backups")}
            assert {f: c for f, c in after.items() if f not in backups} == before
            assert len(backups) in (0, 1), "a complete backup or none"
        else:
            assert p._installed_version(host.plugins_dir) == "0.2.0.0"
            for device in ("sd-A", "sd-B"):
                assert len(list((host.profiles_dir / device / "Blender").iterdir())) == 2
        assert not list(config.rglob(".bcb-*")), "staging folder left behind"
        if ctx.cancel.left >= 0:  # never reached: every check has been tried
            break
    else:
        pytest.fail("the install never ends")
    assert cancelled >= 5


def test_cancelled_profile_copy_gives_no_device_a_profile(tmp_path: Path) -> None:
    """Plugin already up to date: only the profile step runs, and can still be cancelled."""
    host = _host(tmp_path, devices=("sd-A", "sd-B"))
    source = tmp_path / "source"
    source.mkdir()
    for name in ("0 Object.json", "2 Sculpt.json"):
        (source / name).write_text("{}")
    for count in range(5):
        ctx = replace(_ctx(tmp_path, host), cancel=_CancelAt(count))
        with pytest.raises(r.Cancelled):
            r.install_opendeck_profile(source, host.profiles_dir, host.devices, ctx.check)
        assert not _files(host.profiles_dir)
    assert r.install_opendeck_profile(source, host.profiles_dir, host.devices) == ["sd-A", "sd-B"]


def test_elgato_package_is_not_opened_once_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Path] = []
    monkeypatch.setattr(r, "open_with_default_app", opened.append)
    host = p.Host("Stream Deck", True, tmp_path / "Plugins", p.ELGATO_URL)
    ctx = replace(_ctx(tmp_path, host, p.SOURCE_BUNDLED), cancel=_CancelAt(1))
    ctx.package = _package(tmp_path / "b.streamDeckPlugin")
    with pytest.raises(r.Cancelled):
        r.run_step(_step("plugin"), ctx)
    assert not opened
