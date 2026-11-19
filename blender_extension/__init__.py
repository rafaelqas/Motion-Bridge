# SPDX-License-Identifier: GPL-3.0-or-later
"""MotionBridge: semantic hand animation for AI agents and artists.

Register/unregister leave no classes, properties, handlers or timers behind (RF-001).
The extension is self-contained: the core engine is vendored in ``vendor_core`` and no
dependency is installed at runtime.
"""

from __future__ import annotations

from . import api, translations
from .ui import operators, panels, properties

_MODULES = (properties, operators, panels)


def register() -> None:
    for module in _MODULES:
        module.register()
    translations.register(__package__)
    api.startup()


def unregister() -> None:
    api.shutdown()
    translations.unregister(__package__)
    for module in reversed(_MODULES):
        module.unregister()
