# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading bpy paths (`watch`, `property.*`, `query.paths`). THREAD: main.

Resolution is Blender's (`path_resolve`): the whole data path syntax
(attributes, indices, collection keys) without reimplementation. See core/paths.py for
the roots (`bpy.context` by default, `bpy.data.`) and the allowed calls.

Measured cost (Blender 5.3.1): ~0.7 µs per path, ~2.4 µs under an area override.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from typing import Any

from ..context.areas import find_area_override
from ..core import paths
from ..core.values import to_json


class PathError(Exception):
    """Path unresolvable in the current context (missing object, wrong mode…)."""


def resolve(path: str) -> Any:
    """RAW value (struct, Vector…) at the end of `path`. Raises PathError.

    Area paths (`space_data…`) are read in the hovered view.
    """
    import bpy

    if paths.needs_area(path):
        override = find_area_override()
        if override is None:
            raise PathError(f"no area open for {path!r}")
        with bpy.context.temp_override(**override):
            return _resolve_here(bpy, path)
    return _resolve_here(bpy, path)


def _resolve_here(bpy: Any, path: str) -> Any:
    root, rest = paths.split_root(path)
    try:
        if not rest:
            return bpy.data if root == "data" else bpy.context
        base = bpy.data if root == "data" else bpy.context
        if paths.call_start(rest) >= 0:
            return _resolve_call(bpy, base, rest)
        return base.path_resolve(rest)
    except PathError:
        raise
    except Exception as exc:  # noqa: BLE001 - ValueError, AttributeError, ReferenceError…
        raise PathError(str(exc)) from exc


def resolve_parent(path: str) -> tuple[Any, str | int, bool]:
    """(parent struct, last link, is_index) to write at the end of `path`.

    Raises PathError (unresolvable path) or ValueError (syntax).
    """
    import bpy

    root, rest = paths.split_root(path)
    parent_rest, last = paths.split_last(rest)
    if parent_rest:
        parent = resolve(("bpy.data." if root == "data" else "") + parent_rest)
    else:
        parent = bpy.data if root == "data" else bpy.context
    return parent, last, paths.is_subscript(rest)


def read_many(path_list: Iterable[str]) -> dict[str, Any]:
    """Read several paths; a single area override for all the `space_data…` ones."""
    import bpy

    out: dict[str, Any] = {}
    area_paths: list[str] = []
    for path in path_list:
        if paths.needs_area(path):
            area_paths.append(path)
        else:
            out[path] = _read_here(bpy, path)
    if area_paths:
        override = find_area_override()
        if override is None:
            out.update(dict.fromkeys(area_paths))
        else:
            with bpy.context.temp_override(**override):
                for path in area_paths:
                    out[path] = _read_here(bpy, path)
    return out


def _read_here(bpy: Any, path: str) -> Any:
    try:
        return to_json(_resolve_here(bpy, path))
    except PathError:
        return None


def _resolve_call(bpy: Any, base: Any, rest: str) -> Any:
    """`a.b.function(args).rest`: call to a READ_ONLY_CALLS function.

    Arguments: Python literals or context paths (`mode`, `bpy.context.mode`).
    """
    open_at = paths.call_start(rest)
    close_at = _matching_paren(rest, open_at)
    owner_path, _, name = rest[:open_at].rpartition(".")
    if name not in paths.READ_ONLY_CALLS:
        raise ValueError(f"call not allowed: {name!r} (allowed: {sorted(paths.READ_ONLY_CALLS)})")
    try:
        call = ast.parse(f"f{rest[open_at : close_at + 1]}", mode="eval").body
    except SyntaxError as exc:
        raise ValueError(f"invalid arguments in {rest!r}") from exc
    assert isinstance(call, ast.Call)
    args = [_argument(bpy, node) for node in call.args]
    kwargs = {kw.arg: _argument(bpy, kw.value) for kw in call.keywords if kw.arg}
    if kwargs.setdefault("create", False) is not False:
        raise ValueError("read-only: create=True refused")
    owner = base.path_resolve(owner_path) if owner_path else base
    value = getattr(owner, name)(*args, **kwargs)
    suffix = rest[close_at + 1 :].lstrip(".")
    if not suffix:
        return value
    if value is None:
        raise PathError(f"{name}(…) is None")
    return value.path_resolve(suffix)


def _matching_paren(text: str, start: int) -> int:
    depth = 0
    for i, char in paths.unquoted(text, start):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return i
    raise ValueError(f"unclosed parenthesis: {text!r}")


def _argument(bpy: Any, node: ast.expr) -> Any:
    """Literal, or context path (`mode`, `bpy.context.mode`)."""
    if isinstance(node, ast.Constant):
        return node.value
    source = ast.unparse(node)
    root, rest = paths.split_root(source)
    if root != "context" or paths.call_start(rest) >= 0:
        raise ValueError(f"argument not allowed: {source!r}")
    return bpy.context.path_resolve(rest)
