# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which repository the add-on lives in, and the version of a copy (streamdeck/updates.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from blueberry.streamdeck import updates


@pytest.mark.parametrize(
    ("module", "expected"),
    [
        ("bl_ext.user_default.bananadeck", ("user_default", "bananadeck")),
        ("bl_ext.bananadeck_updates.bananadeck", ("bananadeck_updates", "bananadeck")),
        ("blueberry", None),
        ("bl_ext.user_default", None),
        ("other.user_default.bananadeck", None),
    ],
)
def test_split_module(module: str, expected: tuple[str, str] | None) -> None:
    assert updates.split_module(module) == expected


def test_manifest_version(tmp_path: Path) -> None:
    assert updates.manifest_version(tmp_path) is None
    (tmp_path / "blender_manifest.toml").write_text('id = "bananadeck"\nversion = "0.2.0"\n')
    assert updates.manifest_version(tmp_path) == "0.2.0"
    (tmp_path / "blender_manifest.toml").write_text("not toml =")
    assert updates.manifest_version(tmp_path) is None


def test_updates_come_from_the_releases_of_the_plugin() -> None:
    assert "/BananaDeck/releases/latest/download/index.json" in updates.REPOSITORY.url


def test_blueberry_holds_no_update_code() -> None:
    """extensions.blender.org refuses an add-on that handles its updates or adds a repository."""
    package = Path(updates.__file__).resolve().parents[1]
    for path in package.rglob("*.py"):
        if path.relative_to(package).parts[0] in ("streamdeck", "tests"):
            continue
        text = path.read_text(encoding="utf-8")
        assert "releases/latest" not in text, path
        assert "extensions.repos" not in text, path
