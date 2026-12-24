# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Dispatch engine for incoming commands (POST /command). THREAD: main.

No longer contains the ops logic: each op lives in its own module under
`bridge/handlers/` (brush, mode, operator, property, object, query_*).
This file assembles the handler table (dispatch allowlist) via
`build_handlers`, routes `op -> handler`, isolates exceptions (INV-7) and notifies
the UI. Touches `bpy` only through the handlers (never directly here).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..bridge.handlers import HandlerContext, build_handlers
from ..bridge.handlers._shared import (
    CommandResult,
    err,
)
from ..core.logging import get_logger

log = get_logger(__name__)


class CommandExecutor:
    """Dispatch commands to the registered handlers (allowlist)."""

    def __init__(
        self,
        auto_mode_default: bool = True,
        on_executed: Callable[[str, dict[str, Any], CommandResult], None] | None = None,
        allow_scripts: bool = False,
    ) -> None:
        # Notified after EVERY execution (ok or error). Injected by the assembler
        # (__init__.py) to push feedback into the UI overlay, without coupling
        # this module to ui/ (commands only knows a callback).
        self._on_executed = on_executed
        self._context = HandlerContext(auto_mode_default, allow_scripts)
        self._handlers = build_handlers(self._context)

    def allow_scripts(self, allowed: bool) -> None:
        """The preference changed: applies to the next command."""
        self._context.allow_scripts = allowed

    @property
    def ops(self) -> tuple[str, ...]:
        """List of allowed ops."""
        return tuple(self._handlers)

    def execute(self, op: str, params: dict[str, Any]) -> CommandResult:
        """Run `op`. Never raises. THREAD: main thread."""
        handler = self._handlers.get(op)
        if handler is None:
            result = err(400, f"unknown op: {op!r}", op)
        else:
            try:
                result = handler(params)
                result.setdefault("op", op)
            except Exception as e:  # noqa: BLE001 - last-resort safety net (INV-7)
                log.exception("error while running op %s", op)
                result = err(500, str(e), op)
        self._notify(op, params, result)
        return result

    def _notify(
        self, op: str, params: dict[str, Any], result: CommandResult
    ) -> None:
        """Call the on_executed callback (UI). Never raises."""
        if self._on_executed is None:
            return
        try:
            self._on_executed(op, params, result)
        except Exception:  # noqa: BLE001 - UI feedback never breaks the bridge
            log.exception("on_executed callback failed")
