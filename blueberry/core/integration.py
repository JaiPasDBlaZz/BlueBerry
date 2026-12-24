# SPDX-FileCopyrightText: 2026 jaipasdblazz
# SPDX-License-Identifier: GPL-3.0-or-later
"""The optional `integration/` sub-package of an add-on built on this bridge. NEVER imports bpy.

BlueBerry is the bridge alone. Another add-on can ship the same bridge with one more sub-package
next to `core/`, `transport/`…, named `integration`: its preferences, its classes and its
messages are then added to those of the bridge. `load_integration()` is the only way the bridge
reaches it, and nothing else of the bridge may import it.

What the sub-package must offer (all imports that touch bpy inside the functions):

- `preferences_class()`: the add-on preferences, a subclass of
  `preferences.BridgeAddonPreferences`, registered instead of it;
- `classes()`: the other Blender classes to register;
- `connect(transport)`: called each time the server is created, before it starts, to add
  message types with `transport.handle` (see `transport/server.py`);
- `register()` and `unregister()`: called after the bridge has started, and before it stops.

What it may use of the bridge is listed in docs/ARCHITECTURE.md (“Integration”).
"""

from __future__ import annotations

import importlib
import importlib.util
from types import ModuleType

_ROOT_PACKAGE = __package__.rsplit(".", 1)[0]
NAME = "integration"


def load_integration() -> ModuleType | None:
    """The `integration` sub-package, None when the add-on is the bridge alone.

    Looks for it instead of catching ImportError: a broken import inside it must stay
    visible.
    """
    name = f"{_ROOT_PACKAGE}.{NAME}"
    if importlib.util.find_spec(name) is None:
        return None
    return importlib.import_module(name)
