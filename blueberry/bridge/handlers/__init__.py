# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Command handlers package: one module per op (dispatch allowlist).

`build_handlers(ctx)` aggregates the `HANDLERS` dicts of each module and binds the
shared context (HandlerContext) to each handler. It is the only door that
commands.py imports: adding an op = creating a module here and adding it to
`_MODULES`, without touching the dispatch engine.
"""

from __future__ import annotations

from functools import partial

from ...bridge.handlers import (
    asset,
    brush,
    keymap,
    menu,
    mode,
    object,
    operator,
    property,
    query_keymap,
    query_menus,
    query_ops,
    query_radial,
    query_state,
    script,
)
from ...bridge.handlers._shared import (
    CommandResult,
    HandlerContext,
)

# Each module exposes a HANDLERS dict: {op_name: fn(params, ctx)}.
_MODULES = (
    asset,
    brush,
    keymap,
    menu,
    mode,
    operator,
    property,
    object,
    query_keymap,
    query_menus,
    query_ops,
    query_radial,
    query_state,
    script,
)

def build_handlers(
    ctx: HandlerContext,
) -> dict[str, partial[CommandResult]]:
    """Build the {op: handler(params)} table, binding `ctx` to each handler.

    Raises ValueError if two modules declare the same op (safeguard: the dispatch
    allowlist must never have a silent collision).
    """
    handlers: dict[str, partial[CommandResult]] = {}
    for module in _MODULES:
        for op, fn in module.HANDLERS.items():
            if op in handlers:
                raise ValueError(f"op duplicated across handlers: {op!r}")
            handlers[op] = partial(fn, ctx=ctx)
    return handlers


__all__ = ["HandlerContext", "build_handlers"]
