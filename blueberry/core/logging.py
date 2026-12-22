# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Single logging setup for the project. NEVER imports bpy."""

from __future__ import annotations

import logging

# Root logger = the addon package, derived from THIS module (`<package>.core.logging`): it is
# `blueberry` as a classic addon and `bl_ext.<repo>.blueberry`
# once installed as an Extension — `get_logger(__name__)` loggers inherit from it.
_ROOT_NAME = __name__.rsplit(".", 2)[0]
_HANDLER_TAG = "_bcb_handler"


def setup_logging(level: str) -> None:
    """Configure the project's root logger at the requested level.

    Idempotent: when called again (e.g. addon reload), it replaces the
    existing handler instead of stacking a new one.
    """
    logger = logging.getLogger(_ROOT_NAME)
    logger.setLevel(level)
    logger.propagate = False

    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_TAG, False):
            logger.removeHandler(handler)

    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    setattr(handler, _HANDLER_TAG, True)
    logger.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    """Return a child logger of the project's root logger."""
    return logging.getLogger(name)
