"""Safe inventory of bundled upstream plugin modules.

The legacy upstream loader cloned arbitrary extra repositories and ran their
requirements through ``pip`` at import time. Videl's clone runtime never uses
that global loader; this compatibility module only enumerates the bundled
source files. It does not import plugin code, access the network, or execute
external repositories.
"""
from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent


def _local_modules() -> list[str]:
    """List bundled source module names without importing or executing them."""
    modules = []
    for path in sorted(_ROOT.glob("*.py")) + sorted(_ROOT.glob("*/*.py")):
        if path.name == "__init__.py" or not path.is_file():
            continue
        modules.append("AoiMusic.plugins." + ".".join(path.relative_to(_ROOT).with_suffix("").parts))
    return sorted(set(modules))


ALL_MODULES = _local_modules()
__all__ = ["ALL_MODULES"]
