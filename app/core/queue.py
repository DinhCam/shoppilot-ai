"""Lightweight asyncio background queue (zero-setup replacement for Redis/Celery)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)


class AsyncEventQueue:
    """In-process async queue with a clean interface so Redis can be plugged in later."""

    def __init__(self, maxsize: int = 1000) -> None:
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=maxsize)
        self._worker_task: asyncio.Task[None] | None = None
        self._subscribers: list[asyncio.Queue[dict[str, Any]]] = []

    async def enqueue(self, item: dict[str, Any]) -> None:
        await self._queue.put(item)

    def start_worker(self, handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]) -> None:
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._run_loop(handler))

    async def stop_worker(self) -> None:
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    async def broadcast(self, event: dict[str, Any]) -> None:
        for sub in list(self._subscribers):
            if not sub.full():
                await sub.put(event)

    async def _run_loop(
        self, handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]
    ) -> None:
        while True:
            item = await self._queue.get()
            try:
                result = await handler(item)
                if result is not None:
                    await self.broadcast(result)
            except Exception:
                logger.exception("Error processing queued event")
            finally:
                self._queue.task_done()


event_queue = AsyncEventQueue()
