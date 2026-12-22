# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Updates of the add-on, offered and installed by Blender itself. NEVER imports bpy.

BananaDeck is not on extensions.blender.org (it embeds the Stream Deck plugin). Each GitHub
release of the plugin is a static extensions repository instead: next to the `.zip` file it holds
the `index.json` that lists it (`tools/build_release.py --repository`, attached by the CI).
`releases/latest/download/` always answers with the files of the latest release, and the `.zip`
address in the index is relative to it. Once Blender knows that repository and holds the add-on
in it, Blender checks it, shows the update in Preferences ▸ Get Extensions and installs it.
Nothing here checks or downloads anything by itself.

BlueBerry has none of this: this file is in `streamdeck/`, which the vanilla build leaves out.

A copy installed from a `.zip` file lives in a local repository, which Blender never updates.
“Get updates from Blender” moves it: the repository is added, Blender installs the add-on from
it, the settings are copied over and the copy installed from the file is removed.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Repository:
    """Where Blender finds the updates of the add-on."""

    url: str
    name: str  # shown in Get Extensions ▸ Repositories
    module: str  # folder of the repository in Blender


REPOSITORY = Repository(
    "https://github.com/JaiPasDBlaZz/BananaDeck/releases/latest/download/index.json",
    "BananaDeck",
    "bananadeck_updates",
)


def split_module(module: str) -> tuple[str, str] | None:
    """`bl_ext.<repository>.<id>` -> (repository, id). None: not installed as an extension."""
    parts = module.split(".")
    if len(parts) != 3 or parts[0] != "bl_ext":
        return None
    return parts[1], parts[2]


def manifest_version(folder: Path) -> str | None:
    """Version of the extension in `folder`, None if it cannot be read."""
    try:
        manifest = tomllib.loads((folder / "blender_manifest.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = manifest.get("version")
    return str(version) if version else None
