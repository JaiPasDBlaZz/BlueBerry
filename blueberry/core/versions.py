# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Comparing version numbers, of the add-on and of the Stream Deck plugin. NEVER imports bpy."""

from __future__ import annotations

import re

_VERSION = re.compile(
    r"v?([0-9]+(?:\.[0-9]+)*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z.-]+)?"
)

# Numbers, then 1 for a release or 0 for a pre-release, then the pre-release identifiers.
VersionKey = tuple[tuple[int, ...], int, tuple[tuple[int, int, str], ...]]


def parse_version(text: str | None) -> VersionKey | None:
    """Sortable key of a version, ordered like semver. None if it is not a version.

    Any count of numbers is accepted, zeros at the end do not matter: the Stream Deck manifest
    says `0.1.0.0` where the repositories say `0.1.0`.
    """
    match = _VERSION.fullmatch((text or "").strip())
    if match is None:
        return None
    numbers = [int(n) for n in match[1].split(".")]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    if match[2] is None:
        return tuple(numbers), 1, ()
    identifiers = tuple(
        (0, int(i), "") if i.isdecimal() else (1, 0, i) for i in match[2].split(".")
    )
    return tuple(numbers), 0, identifiers


def is_update(candidate: str | None, installed: str | None) -> bool:
    """Whether `candidate` may replace the `installed` plugin (None: not installed).

    An unreadable candidate never replaces a plugin; an unreadable installed version is
    replaced, its manifest is damaged.
    """
    if installed is None:
        return True
    new, old = parse_version(candidate), parse_version(installed)
    return new is not None and (old is None or new > old)


def is_older(candidate: str | None, installed: str | None) -> bool:
    new, old = parse_version(candidate), parse_version(installed)
    return new is not None and old is not None and new < old
