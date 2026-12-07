"""Compatibility import for the active AoiMusic clone-worker module."""
import sys as _sys
from .AoiMusic.clone_worker import handlers as _implementation

_sys.modules[__name__] = _implementation
