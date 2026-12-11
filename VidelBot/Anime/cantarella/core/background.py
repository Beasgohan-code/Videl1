"""Strongly referenced background tasks for the standalone Cantarella runtime."""
from __future__ import annotations

import asyncio
import logging

log = logging.getLogger("cantarella.background")
_TASKS: set[asyncio.Task] = set()


def spawn_task(coro, *, name: str = "cantarella-bg") -> asyncio.Task:
    """Keep a task alive until completion and report failures through logging."""
    task = asyncio.create_task(coro, name=name)
    _TASKS.add(task)

    def _done(finished: asyncio.Task) -> None:
        _TASKS.discard(finished)
        if finished.cancelled():
            return
        error = finished.exception()
        if error is not None:
            log.error("background task %r failed", finished.get_name(), exc_info=error)

    task.add_done_callback(_done)
    return task


async def cancel_all(timeout: float = 5.0) -> int:
    """Cancel and drain owned tasks before the Telegram client shuts down."""
    pending = [task for task in tuple(_TASKS) if not task.done()]
    for task in pending:
        task.cancel()
    if pending:
        try:
            await asyncio.wait_for(
                asyncio.gather(*pending, return_exceptions=True), timeout=max(0.1, timeout)
            )
        except asyncio.TimeoutError:
            log.warning("timed out draining %d background tasks", len(pending))
    return len(pending)
