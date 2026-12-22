# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""First installation: the assistant opens by itself once, never after an update."""

from __future__ import annotations

import json
from pathlib import Path

from blueberry.streamdeck import first_run


def test_first_time_on_this_computer(tmp_path: Path) -> None:
    assert first_run.is_first(tmp_path, None)


def test_not_offered_again_once_marked(tmp_path: Path) -> None:
    first_run.mark(tmp_path, "0.1.0")
    assert not first_run.is_first(tmp_path, None)
    saved = json.loads(first_run.marker_path(tmp_path).read_text(encoding="utf-8"))
    assert saved["version"] == "0.1.0"


def test_installed_plugin_means_an_update(tmp_path: Path) -> None:
    # The add-on was used before the marker existed: the plugin is there already.
    assert not first_run.is_first(tmp_path, "0.1.0")


def test_marker_that_cannot_be_written_is_not_an_error(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("not a folder", encoding="utf-8")
    first_run.mark(blocked)
    assert first_run.is_first(blocked, None)
