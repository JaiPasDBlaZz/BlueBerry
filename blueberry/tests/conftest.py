# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes the blueberry package importable for tests outside Blender."""

from __future__ import annotations

import pathlib
import sys

# parents[2] = repository root (contains the blueberry/ folder)
_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
