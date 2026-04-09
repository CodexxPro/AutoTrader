from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from hydra_scalp.core.models import MarketStats, OrderBookTop, TradePrint


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class MarketDataConfig:
    atr_window_seconds: int = 300
    volume_window_seconds: int = 60
    delta_window_seconds: int = 30
    reclaim_window_seconds: int = 120
    ema_fast_alpha: float = 0.35
    ema_slow_alpha: float = 0.08


class MarketDataWindow:
    def __init__(self, symbol: str, config: MarketDataConfig | None = None) -> None:
        self.symbol = symbol
        self.config = config or MarketDataConfig()
        self._trades: deque[TradePrint] = deque()
        self._mids: deque[tuple[datetime, float]] = deque()
        self._last_book_ts: datetime | None = None
        self._last_top: OrderBookTop | None = None
        self._ema_fast = 0.0
        self._ema_slow = 0.0

    def update_orderbook(self, top: OrderBookTop) -> MarketStats:
        self._last_top = top
        self._last_book_ts = top.ts
        mid = top.mid
        if mid > 0:
            self._mids.append((top.ts, mid))
            self._prune(now=top.ts)
            if self._ema_fast == 0.0:
                self._ema_fast = mid
            else:
                self._ema_fast = (self.config.ema_fast_alpha * mid) + ((1 - self.config.ema_fast_alpha) * self._ema_fast)
            if self._ema_slow == 0.0:
                self._ema_slow = mid
            else:
                self._ema_slow = (self.config.ema_slow_alpha * mid) + ((1 - self.config.ema_slow_alpha) * self._ema_slow)
        return self.snapshot(now=top.ts)

    def update_trade(self, trade: TradePrint) -> MarketStats:
        self._trades.append(trade)
        self._prune(now=trade.ts)
        if self._last_top is None:
            synthetic = OrderBookTop(
                symbol=trade.symbol,
                bid=trade.price,
                ask=trade.price,
                bid_size=0.0,
                ask_size=0.0,
                ts=trade.ts,
            )
            self._last_top = synthetic
            self._last_book_ts = trade.ts
        return self.snapshot(now=trade.ts)

    def snapshot(self, *, now: datetime | None = None) -> MarketStats:
        now = now or _utcnow()
        self._prune(now=now)
        top = self._last_top
        mids = [mid for _, mid in self._mids]
        recent_low = min(mids) if mids else 0.0
        recent_high = max(mids) if mids else 0.0
        trades = list(self._trades)
        volume_1m = sum(item.price * item.size for item in trades if (now - item.ts).total_seconds() <= self.config.volume_window_seconds)
        delta_30s = sum(
            item.price * item.size if "BUY" in item.side.value else -(item.price * item.size)
            for item in trades
            if (now - item.ts).total_seconds() <= self.config.delta_window_seconds
        )
        delta_denominator = sum(
            item.price * item.size for item in trades if (now - item.ts).total_seconds() <= self.config.delta_window_seconds
        )
        delta_ratio = 0.0 if delta_denominator <= 0 else delta_30s / delta_denominator
        vwap_num = sum(item.price * item.size for item in trades)
        vwap_den = sum(item.size for item in trades)
        vwap = 0.0 if vwap_den <= 0 else vwap_num / vwap_den
        atr_bps = 0.0
        if len(mids) >= 2:
            abs_moves = [abs((right - left) / left) * 10_000 for left, right in zip(mids, mids[1:]) if left > 0]
            atr_bps = sum(abs_moves) / len(abs_moves) if abs_moves else 0.0
        last_price = mids[-1] if mids else (trades[-1].price if trades else 0.0)
        reclaimed_recent_low = bool(recent_low and last_price > recent_low and last_price >= vwap > 0)
        lost_recent_high = bool(recent_high and last_price < recent_high and last_price <= vwap and vwap > 0)
        spread_bps = 0.0
        bid_imbalance = 0.0
        ask_imbalance = 0.0
        age_ms = 0
        if top is not None and top.mid > 0:
            spread_bps = (top.spread / top.mid) * 10_000
            denom = top.bid_size + top.ask_size
            imbalance = 0.0 if denom <= 0 else (top.bid_size - top.ask_size) / denom
            bid_imbalance = max(imbalance, 0.0)
            ask_imbalance = max(-imbalance, 0.0)
        if self._last_book_ts is not None:
            age_ms = max(int((now - self._last_book_ts).total_seconds() * 1000), 0)
        return MarketStats(
            symbol=self.symbol,
            last_price=last_price,
            vwap=vwap,
            volume_1m=volume_1m,
            delta_30s=delta_30s,
            delta_ratio_30s=delta_ratio,
            atr_bps=atr_bps,
            ema_fast=self._ema_fast,
            ema_slow=self._ema_slow,
            recent_low=recent_low,
            recent_high=recent_high,
            reclaimed_recent_low=reclaimed_recent_low,
            lost_recent_high=lost_recent_high,
            bid_imbalance=bid_imbalance,
            ask_imbalance=ask_imbalance,
            spread_bps=spread_bps,
            book_age_ms=age_ms,
            ts=now,
        )

    def _prune(self, *, now: datetime) -> None:
        trade_cutoff = now - timedelta(seconds=max(self.config.volume_window_seconds, self.config.reclaim_window_seconds))
        while self._trades and self._trades[0].ts < trade_cutoff:
            self._trades.popleft()
        mid_cutoff = now - timedelta(seconds=max(self.config.atr_window_seconds, self.config.reclaim_window_seconds))
        while self._mids and self._mids[0][0] < mid_cutoff:
            self._mids.popleft()
