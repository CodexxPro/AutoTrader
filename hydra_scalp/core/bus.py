from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable

from hydra_scalp.core.events import Event, EventType
from hydra_scalp.infra.logging import get_logger

Handler = Callable[[Event], Awaitable[None]]


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[EventType, list[Handler]] = defaultdict(list)
        self.log = get_logger(__name__)

    def subscribe(self, event_type: EventType, handler: Handler) -> None:
        self._subs[event_type].append(handler)

    async def publish(self, event: Event) -> None:
        handlers = self._subs.get(event.event_type, [])
        if not handlers:
            return
        results = await asyncio.gather(*(handler(event) for handler in handlers), return_exceptions=True)
        for handler, result in zip(handlers, results, strict=False):
            if isinstance(result, Exception):
                self.log.warning(
                    "event_handler_failed",
                    event_type=event.event_type.value,
                    source=event.source,
                    handler=getattr(handler, "__qualname__", repr(handler)),
                    error=str(result),
                )
