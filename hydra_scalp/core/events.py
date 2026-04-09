from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class EventType(str, Enum):
    ORDERBOOK = "orderbook"
    TRADE = "trade"
    SIGNAL = "signal"
    ORDER_INTENT = "order_intent"
    ORDER_ACK = "order_ack"
    ORDER_STATE = "order_state"
    FILL = "fill"
    POSITION = "position"
    BALANCE = "balance"
    MARKET = "market"
    FUNDING = "funding"
    RECONCILIATION = "reconciliation"
    ALERT = "alert"
    HEARTBEAT = "heartbeat"
    RAW = "raw"


@dataclass(slots=True)
class Event:
    event_type: EventType
    payload: dict[str, Any]
    source: str
    event_id: str = field(default_factory=lambda: str(uuid4()))
    ts: datetime = field(default_factory=utcnow)
