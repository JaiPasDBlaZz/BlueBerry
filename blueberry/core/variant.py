# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which build of the addon is running. NEVER imports bpy.

Two builds come out of this repository (`tools/build_release.py --variant`):

- “streamdeck”: everything;
- “vanilla”: the bridge alone, without the `streamdeck/` folder.

`load_streamdeck()` is the only way the rest of the addon reaches that folder.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from types import ModuleType

_ROOT = Path(__file__).resolve().parents[1]
_ROOT_PACKAGE = __package__.rsplit(".", 1)[0]


def load_streamdeck() -> ModuleType | None:
    """Stream Deck integration package, None in the vanilla build.

    Looks at the disk instead of catching ImportError: a broken import in the
    integration must stay visible.
    """
    if not (_ROOT / "streamdeck" / "__init__.py").is_file():
        return None
    return importlib.import_module(f"{_ROOT_PACKAGE}.streamdeck")
