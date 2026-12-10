from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request

from .models import utc_now_iso


class EventBus:
    """In-memory pub/sub SSE event bus broadcasting studio updates to all connected UI tabs."""

    def __init__(self, max_queue_size: int = 200) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._max_queue_size = max_queue_size

    async def publish(self, event_type: str, data: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {
            "type": event_type,
            "timestamp": utc_now_iso(),
        }
        if data:
            payload.update(data)

        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except Exception:
                dead.append(queue)
        for queue in dead:
            self._subscribers.discard(queue)

    async def stream(
        self,
        request: Request,
        heartbeat_seconds: float = 15.0,
    ) -> AsyncIterator[str]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers.add(queue)
        try:
            hello = json.dumps(
                {"type": "connected", "timestamp": utc_now_iso()},
                ensure_ascii=False,
            )
            yield f"data: {hello}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            self._subscribers.discard(queue)
