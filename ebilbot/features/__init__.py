"""Built-in features. Each module calls ``@registry.feature`` on import."""

from __future__ import annotations

import importlib
import pkgutil

_DISCOVERED = False


def discover_features() -> None:
    """Import every feature module once so it registers itself.

    Modules whose names start with ``_`` are ignored. That is the extension
    point: add ``ebilbot/features/your_feature.py``, decorate a ``Feature``
    subclass, and the next startup loads it. No edit to the bot core.
    """
    global _DISCOVERED
    if _DISCOVERED:
        return
    package = importlib.import_module("ebilbot.features")
    for module in pkgutil.iter_modules(package.__path__):
        if module.name.startswith("_") or not module.name.isidentifier():
            continue
        # Names come from pkgutil.iter_modules of this package, not from user input.
        importlib.import_module(f"ebilbot.features.{module.name}")  # nosemgrep: python.lang.security.audit.non-literal-import.non-literal-import
    _DISCOVERED = True
