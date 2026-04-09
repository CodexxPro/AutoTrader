from hydra_scalp.core.models import MarketStats, OrderBookTop
from hydra_scalp.strategies.maker_scalp import MakerScalpConfig, MakerScalpStrategy


def test_maker_scalp_emits_signal_when_edge_exists() -> None:
    strategy = MakerScalpStrategy(
        MakerScalpConfig(
            min_spread_bps=3.0,
            min_book_imbalance=0.05,
            max_realized_vol_bps=12.0,
            min_expected_edge_bps=4.0,
            order_ttl_ms=1500,
            time_stop_seconds=20,
            min_volume_1m=10_000.0,
            min_atr_bps=12.0,
            max_atr_bps=120.0,
            min_delta_ratio_30s=0.05,
            trend_ema_spread_bps=2.0,
            maker_fee_bps=0.5,
            slippage_bps=0.5,
            edge_multiple=3.0,
        )
    )
    top = OrderBookTop(
        symbol="BTC-USD",
        bid=100.0,
        ask=100.1,
        bid_size=10.0,
        ask_size=1.0,
    )
    stats = MarketStats(
        symbol="BTC-USD",
        last_price=100.1,
        vwap=100.02,
        volume_1m=20_000.0,
        delta_30s=2_000.0,
        delta_ratio_30s=0.12,
        atr_bps=20.0,
        ema_fast=100.25,
        ema_slow=100.0,
        recent_low=99.9,
        recent_high=100.2,
        reclaimed_recent_low=True,
        lost_recent_high=False,
        bid_imbalance=0.25,
        ask_imbalance=0.0,
        spread_bps=9.995,
        book_age_ms=20,
    )
    signal = strategy.on_orderbook(top, stats)
    assert signal is not None
