"""Strong-reference tracking for fire-and-forget Music worker coroutines."""
from __future__ import annotations

import asyncio
import logging

log = logging.getLogger("AoiMusic.background")
_TASKS: set[asyncio.Task] = set()


def _finished(task: asyncio.Task) -> None:
    _TASKS.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        log.error("Background task %r failed: %s", task.get_name(), error, exc_info=error)


def spawn(coro, *, name: str = "music-background") -> asyncio.Task:
    """Schedule a coroutine, retain it until completion, and report uncaught errors."""
    task = asyncio.get_running_loop().create_task(coro, name=name)
    _TASKS.add(task)
    task.add_done_callback(_finished)
    return task
