# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""Primitives shared by all command handlers. THREAD: main.

Contains what is common to several ops (ok/err responses, mode handling,
VIEW_3D override) but NO op-specific logic: each op lives in its
own module (brush.py, operator.py, …). Imports bpy only lazily.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ...bridge.modes import MODE_SET_TO_CONTEXT
from ...context.areas import find_area_override
from ...core.logging import get_logger

log = get_logger(__name__)

CommandResult = dict[str, Any]
# All handlers have the same signature: (params, ctx) -> CommandResult.
# ctx (HandlerContext) carries the shared state (auto_mode) and the mode helpers.
Handler = Callable[[dict[str, Any], "HandlerContext"], CommandResult]


def ok(result: dict[str, Any]) -> CommandResult:
    return {"status": "ok", "code": 200, "result": result}


def err(code: int, message: str, op: str | None = None) -> CommandResult:
    payload: CommandResult = {"status": "error", "code": code, "error": message}
    if op is not None:
        payload["op"] = op
    return payload


SCRIPTS_OFF = (
    "scripts are turned off in Blender: Preferences ▸ Add-ons ▸ this add-on ▸ "
    "Allow clients to run scripts"
)


class HandlerContext:
    """Shared state injected into each handler (auto_mode + mode helpers).

    Replaces the old state carried by CommandExecutor. Immutable in practice:
    only `auto_mode_default` is kept, the rest is pure logic.
    """

    def __init__(self, auto_mode_default: bool = True, allow_scripts: bool = False) -> None:
        self.auto_mode_default = auto_mode_default
        # The only value that changes while the bridge runs: the preference applies at once.
        self.allow_scripts = allow_scripts

    def refuse_scripts(self) -> CommandResult | None:
        """None if clients may run Python files, otherwise an err 403 saying where to allow it."""
        if self.allow_scripts:
            return None
        return err(403, SCRIPTS_OFF)

    def resolve_auto(self, params: dict[str, Any]) -> bool:
        """auto_mode from the param if explicit, otherwise the global preference."""
        v = params.get("auto_mode")
        return v if isinstance(v, bool) else self.auto_mode_default

    def ensure_mode(self, required: str | None, auto: bool) -> CommandResult | None:
        """Ensure the required mode. None => OK; CommandResult => stop (409).

        If `auto`, switches via object.mode_set; otherwise refuses (409) like
        brush.activate.
        """
        import bpy

        if required is None:
            return None
        accepted = MODE_SET_TO_CONTEXT.get(required)
        if accepted is None:
            return err(400, f"unknown required mode: {required!r}")
        current = getattr(bpy.context, "mode", None)
        if current in accepted:
            return None
        if not auto:
            return err(
                409,
                f"current mode {current!r} incompatible with {required} "
                f"(auto_mode disabled: send mode.set first)",
            )
        mode_err = self.do_mode_set(required)
        if mode_err is not None:
            return mode_err
        current = getattr(bpy.context, "mode", None)
        if current not in accepted:
            return err(
                409, f"switching to {required} not possible (current mode {current!r})"
            )
        return None

    def do_mode_set(self, mode: str, toggle: bool = False) -> CommandResult | None:
        """Call object.mode_set under override. None => OK; otherwise an error."""
        import bpy

        if getattr(bpy.context, "active_object", None) is None:
            return err(409, "no active object to change mode")
        override = find_view3d_override()
        kwargs = {"mode": mode, "toggle": toggle}
        try:
            if override is not None:
                with bpy.context.temp_override(**override):
                    res = bpy.ops.object.mode_set(**kwargs)
            else:
                res = bpy.ops.object.mode_set(**kwargs)
        except TypeError:  # not in the enum: a mode this kind of object does not have
            return err(409, f"the active object has no {mode} mode")
        except RuntimeError as e:
            return err(409, f"mode_set failed: {e}")
        if "FINISHED" not in res and "CANCELLED" not in res:
            return err(500, f"mode_set not finalized: {res}")
        return None


def enum_flags_to_sets(value: Any, rna_prop: Any) -> Any:
    """A multi-value enum is a list in JSON and a `set` in bpy; nested operators included."""
    if isinstance(value, list) and getattr(rna_prop, "is_enum_flag", False):
        return set(value)
    if isinstance(value, dict):
        nested = getattr(getattr(rna_prop, "fixed_type", None), "properties", None)
        if nested is not None:
            return {k: enum_flags_to_sets(v, nested.get(k)) for k, v in value.items()}
    return value


def find_view3d_override() -> dict[str, Any] | None:
    """Context of a 3D View (hovered one preferred). THREAD: main."""
    return find_area_override("VIEW_3D")
