from __future__ import annotations

from hydra_scalp.core.models import Fill, Side
from hydra_scalp.core.portfolio import Portfolio


def test_apply_fill_adds_only_newly_realized_pnl_to_equity() -> None:
    portfolio = Portfolio()

    portfolio.apply_fill(
        Fill(
            symbol="BTC-USD",
            side=Side.BUY,
            size=2.0,
            price=100.0,
            fee_usd=0.0,
            client_order_id="open",
        )
    )
    portfolio.apply_fill(
        Fill(
            symbol="BTC-USD",
            side=Side.SELL,
            size=1.0,
            price=110.0,
            fee_usd=0.0,
            client_order_id="close-1",
        )
    )
    assert portfolio.balance.equity_usd == 1010.0

    portfolio.apply_fill(
        Fill(
            symbol="BTC-USD",
            side=Side.SELL,
            size=1.0,
            price=120.0,
            fee_usd=0.0,
            client_order_id="close-2",
        )
    )
    assert portfolio.balance.equity_usd == 1030.0
