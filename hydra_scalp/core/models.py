from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    LIMIT = "LIMIT"
    MARKET = "MARKET"


class OrderStatus(str, Enum):
    NEW = "NEW"
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    EXPIRED = "EXPIRED"
    REJECTED = "REJECTED"
    UNKNOWN = "UNKNOWN"


class SignalAction(str, Enum):
    ENTER_LONG = "ENTER_LONG"
    ENTER_SHORT = "ENTER_SHORT"
    EXIT = "EXIT"
    HOLD = "HOLD"


@dataclass(slots=True)
class OrderBookTop:
    symbol: str
    bid: float
    ask: float
    bid_size: float
    ask_size: float
    ts: datetime = field(default_factory=utcnow)

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def spread(self) -> float:
        return max(self.ask - self.bid, 0.0)

    @property
    def imbalance(self) -> float:
        denom = self.bid_size + self.ask_size
        return 0.0 if denom <= 0 else (self.bid_size - self.ask_size) / denom


@dataclass(slots=True)
class Signal:
    symbol: str
    action: SignalAction
    confidence: float
    expected_edge_bps: float
    reason: str
    regime: str = ""
    setup: str = ""
    trigger: str = ""
    ts: datetime = field(default_factory=utcnow)


@dataclass(slots=True)
class OrderIntent:
    symbol: str
    side: Side
    order_type: OrderType
    size: float
    price: float | None
    reduce_only: bool = False
    post_only: bool = True
    strategy: str = "unknown"
    client_order_id: str = ""


@dataclass(slots=True)
class OrderState:
    client_order_id: str
    symbol: str
    side: Side
    order_type: OrderType
    size: float
    price: float | None
    status: OrderStatus = OrderStatus.UNKNOWN
    filled_size: float = 0.0
    exchange_order_id: str = ""
    reduce_only: bool = False
    post_only: bool = True
    ts: datetime = field(default_factory=utcnow)
    updated_at: datetime = field(default_factory=utcnow)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def open_size(self) -> float:
        return max(self.size - self.filled_size, 0.0)

    @property
    def is_open(self) -> bool:
        return self.status in {OrderStatus.NEW, OrderStatus.OPEN, OrderStatus.PARTIALLY_FILLED}


@dataclass(slots=True)
class Fill:
    symbol: str
    side: Side
    size: float
    price: float
    fee_usd: float
    client_order_id: str
    exchange_order_id: str = ""
    fill_id: str = ""
    liquidity: str = ""
    ts: datetime = field(default_factory=utcnow)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Position:
    symbol: str
    size: float = 0.0
    entry_price: float = 0.0
    mark_price: float = 0.0
    realized_pnl_usd: float = 0.0
    unrealized_pnl_usd: float = 0.0
    updated_at: datetime = field(default_factory=utcnow)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_open(self) -> bool:
        return self.size != 0.0

    @property
    def notional_usd(self) -> float:
        px = self.mark_price or self.entry_price
        return abs(self.size) * px


@dataclass(slots=True)
class Balance:
    equity_usd: float
    free_collateral_usd: float
    quote_balance_usd: float = 0.0
    ts: datetime = field(default_factory=utcnow)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class FundingSnapshot:
    symbol: str
    next_funding_rate: float
    oracle_price: float = 0.0
    next_funding_at: datetime | None = None
    effective_at: datetime | None = None
    observed_at: datetime = field(default_factory=utcnow)
    source: str = "unknown"
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def abs_bps(self) -> float:
        return abs(self.next_funding_rate) * 10_000


@dataclass(slots=True)
class TradePrint:
    symbol: str
    price: float
    size: float
    side: Side
    ts: datetime = field(default_factory=utcnow)
    trade_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class MarketStats:
    symbol: str
    last_price: float = 0.0
    vwap: float = 0.0
    volume_1m: float = 0.0
    delta_30s: float = 0.0
    delta_ratio_30s: float = 0.0
    atr_bps: float = 0.0
    ema_fast: float = 0.0
    ema_slow: float = 0.0
    recent_low: float = 0.0
    recent_high: float = 0.0
    reclaimed_recent_low: bool = False
    lost_recent_high: bool = False
    bid_imbalance: float = 0.0
    ask_imbalance: float = 0.0
    spread_bps: float = 0.0
    book_age_ms: int = 0
    ts: datetime = field(default_factory=utcnow)
