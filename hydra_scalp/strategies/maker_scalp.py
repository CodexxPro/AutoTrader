from __future__ import annotations

from dataclasses import dataclass

from hydra_scalp.core.models import MarketStats, OrderBookTop, Signal, SignalAction
from hydra_scalp.strategies.base import Strategy


@dataclass(slots=True)
class MakerScalpConfig:
    min_spread_bps: float
    min_book_imbalance: float
    max_realized_vol_bps: float
    min_expected_edge_bps: float
    order_ttl_ms: int
    time_stop_seconds: int
    min_volume_1m: float = 10_000.0
    min_atr_bps: float = 12.0
    max_atr_bps: float = 120.0
    min_delta_ratio_30s: float = 0.05
    trend_ema_spread_bps: float = 2.0
    maker_fee_bps: float = 0.5
    slippage_bps: float = 0.5
    edge_multiple: float = 3.0


class MakerScalpStrategy(Strategy):
    name = "maker_scalp"

    def __init__(self, config: MakerScalpConfig) -> None:
        self.config = config

    def on_orderbook(self, top: OrderBookTop, stats: MarketStats) -> Signal | None:
        if top.mid <= 0:
            return None
        spread_bps = (top.spread / top.mid) * 10_000
        if spread_bps < self.config.min_spread_bps:
            return None
        if stats.volume_1m < self.config.min_volume_1m:
            return None
        if not (self.config.min_atr_bps <= stats.atr_bps <= self.config.max_atr_bps):
            return None
        if abs(top.imbalance) < self.config.min_book_imbalance:
            return None
        trend_bps = 0.0 if top.mid <= 0 else abs((stats.ema_fast - stats.ema_slow) / top.mid) * 10_000
        if trend_bps < self.config.trend_ema_spread_bps:
            return None
        long_regime = stats.ema_fast > stats.ema_slow and stats.delta_ratio_30s >= self.config.min_delta_ratio_30s
        short_regime = stats.ema_fast < stats.ema_slow and stats.delta_ratio_30s <= -self.config.min_delta_ratio_30s
        long_setup = stats.last_price >= stats.vwap and stats.reclaimed_recent_low
        short_setup = stats.last_price <= stats.vwap and stats.lost_recent_high
        long_trigger = top.imbalance > self.config.min_book_imbalance and stats.bid_imbalance > self.config.min_book_imbalance
        short_trigger = top.imbalance < -self.config.min_book_imbalance and stats.ask_imbalance > self.config.min_book_imbalance
        if long_regime and long_setup and long_trigger:
            action = SignalAction.ENTER_LONG
            regime = "trend_up"
            setup = "pullback_reclaim_vwap"
            trigger = "bid_imbalance_delta_confirmed"
        elif short_regime and short_setup and short_trigger:
            action = SignalAction.ENTER_SHORT
            regime = "trend_down"
            setup = "rejection_below_vwap"
            trigger = "ask_imbalance_delta_confirmed"
        else:
            return None
        friction_bps = spread_bps + self.config.maker_fee_bps + self.config.slippage_bps
        expected_move_bps = trend_bps + (abs(stats.delta_ratio_30s) * max(stats.atr_bps, spread_bps)) + (abs(top.imbalance) * stats.atr_bps)
        if expected_move_bps < self.config.min_expected_edge_bps:
            return None
        if expected_move_bps <= self.config.edge_multiple * friction_bps:
            return None
        return Signal(
            symbol=top.symbol,
            action=action,
            confidence=min(abs(top.imbalance), 1.0),
            expected_edge_bps=expected_move_bps,
            reason=(
                f"regime={regime} setup={setup} trigger={trigger} "
                f"spread={spread_bps:.2f}bps atr={stats.atr_bps:.2f}bps "
                f"vol1m={stats.volume_1m:.2f} delta30={stats.delta_ratio_30s:.3f}"
            ),
            regime=regime,
            setup=setup,
            trigger=trigger,
        )
