from __future__ import annotations

from datetime import datetime, timezone

from hydra_scalp.adapters.dydx.parsing import normalize_trades
from hydra_scalp.core.market_data import MarketDataWindow
from hydra_scalp.core.models import OrderBookTop


def test_normalize_trades_extracts_trade_rows() -> None:
    trades = normalize_trades(
        "BTC-USD",
        {
            "contents": {
                "trades": [
                    {
                        "id": "t1",
                        "size": "0.01",
                        "price": "70000",
                        "side": "BUY",
                        "createdAt": "2026-04-08T00:00:00Z",
                    }
                ]
            }
        },
    )

    assert len(trades) == 1
    assert trades[0].symbol == "BTC-USD"
    assert trades[0].price == 70000.0


def test_market_data_window_computes_volume_atr_and_reclaim() -> None:
    window = MarketDataWindow("BTC-USD")
    now = datetime(2026, 4, 8, 0, 0, 0, tzinfo=timezone.utc)
    for idx, price in enumerate((100.0, 100.2, 100.4, 100.35, 100.5), start=1):
        top = OrderBookTop(
            symbol="BTC-USD",
            bid=price - 0.05,
            ask=price + 0.05,
            bid_size=1000.0,
            ask_size=800.0,
            ts=now.replace(second=idx),
        )
        stats = window.update_orderbook(top)
        window.update_trade(
            normalize_trades(
                "BTC-USD",
                {
                    "contents": {
                        "trades": [
                            {
                                "id": f"t{idx}",
                                "size": "0.2",
                                "price": str(price),
                                "side": "BUY",
                                "createdAt": now.replace(second=idx).isoformat().replace("+00:00", "Z"),
                            }
                        ]
                    }
                },
            )[0]
        )

    assert stats.atr_bps > 0
    assert stats.volume_1m >= 0
    assert stats.last_price > 0
