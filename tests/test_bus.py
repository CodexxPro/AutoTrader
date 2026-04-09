from __future__ import annotations

import pytest

from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.events import Event, EventType


@pytest.mark.asyncio
async def test_event_bus_contains_handler_exceptions() -> None:
    bus = EventBus()
    seen: list[str] = []

    async def broken_handler(event: Event) -> None:
        raise RuntimeError("boom")

    async def healthy_handler(event: Event) -> None:
        seen.append(event.event_id)

    bus.subscribe(EventType.ORDERBOOK, broken_handler)
    bus.subscribe(EventType.ORDERBOOK, healthy_handler)

    await bus.publish(Event(event_type=EventType.ORDERBOOK, payload={}, source="test"))

    assert len(seen) == 1
