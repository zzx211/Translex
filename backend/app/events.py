from __future__ import annotations

import asyncio
from typing import Any

from .utils import json_dumps, new_id, utc_now


class EventBroker:
    """In-process pub/sub for SSE. Slow clients drop oldest events and resync."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self, maxsize: int = 256) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        async with self._lock:
            self._subscribers.add(queue)
        return queue

    async def unsubscribe(self, queue: asyncio.Queue) -> None:
        async with self._lock:
            self._subscribers.discard(queue)

    def publish_nowait(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {
            "id": new_id(),
            "type": event_type,
            "timestamp": utc_now(),
            "data": payload,
        }
        message = f"event: {event_type}\nid: {event['id']}\ndata: {json_dumps(event)}\n\n"
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                pass

    async def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        self.publish_nowait(event_type, payload)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)
