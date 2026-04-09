from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.events import Event, EventType
from hydra_scalp.infra.logging import get_logger


class JsonlEventRecorder:
    def __init__(self, path: str | Path, event_types: list[EventType] | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.event_types = set(event_types or [EventType.ORDERBOOK, EventType.TRADE])
        self._lock = asyncio.Lock()
        self.log = get_logger(__name__)

    def attach(self, bus: EventBus) -> None:
        for event_type in self.event_types:
            bus.subscribe(event_type, self._handle)

    async def _handle(self, event: Event) -> None:
        row = {
            "event_id": event.event_id,
            "event_type": event.event_type.value,
            "source": event.source,
            "ts": event.ts.isoformat(),
            "payload": _json_safe(event.payload),
        }
        async with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, separators=(",", ":")) + "\n")


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, set):
        return [_json_safe(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


class ReplayMarketDataStream:
    def __init__(
        self,
        bus: EventBus,
        path: str | Path,
        *,
        speed: float = 1.0,
        loop: bool = False,
    ) -> None:
        self.bus = bus
        self.path = Path(path)
        self.speed = speed
        self.loop = loop
        self.log = get_logger(__name__)

    async def stream(self) -> None:
        while True:
            previous_ts: datetime | None = None
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                row: dict[str, Any] = json.loads(line)
                event_ts = datetime.fromisoformat(row["ts"])
                if previous_ts is not None:
                    delay = max((event_ts - previous_ts).total_seconds() / self.speed, 0.0)
                    if delay:
                        await asyncio.sleep(delay)
                previous_ts = event_ts
                event = Event(
                    event_type=EventType(row["event_type"]),
                    payload=row["payload"],
                    source=f"replay:{row['source']}",
                )
                await self.bus.publish(event)
            self.log.info("replay_completed", path=str(self.path), loop=self.loop)
            if not self.loop:
                return
