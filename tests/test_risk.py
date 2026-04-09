from hydra_scalp.core.models import Balance, OrderIntent, OrderType, Position, Side
from hydra_scalp.core.risk import RiskConfig, RiskEngine, RiskViolation


def test_risk_blocks_excess_notional() -> None:
    engine = RiskEngine(
        RiskConfig(
            max_leverage=3.0,
            max_position_notional_usd=100.0,
            max_margin_per_trade_usd=50.0,
            max_daily_loss_pct=1.5,
            max_trade_risk_pct=0.2,
            max_open_positions=1,
            cooldown_seconds=30,
            max_spread_bps=8.0,
            min_top_depth=500.0,
        )
    )

    intent = OrderIntent(
        symbol="BTC-USD",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        size=1.0,
        price=200.0,
    )

    try:
        engine.validate_order(
            balance=Balance(equity_usd=1000.0, free_collateral_usd=1000.0),
            position=Position(symbol="BTC-USD"),
            intent=intent,
            mark_price=200.0,
            open_positions=0,
            spread_bps=1.0,
            bid_size=1_000.0,
            ask_size=1_000.0,
        )
    except RiskViolation:
        assert True
    else:
        assert False, "Expected RiskViolation"


def test_risk_allows_additive_entry_when_caps_are_respected() -> None:
    engine = RiskEngine(
        RiskConfig(
            max_leverage=3.0,
            max_position_notional_usd=1_000.0,
            max_margin_per_trade_usd=500.0,
            max_daily_loss_pct=1.5,
            max_trade_risk_pct=0.2,
            max_open_positions=1,
            cooldown_seconds=30,
            max_spread_bps=8.0,
            min_top_depth=500.0,
        )
    )

    intent = OrderIntent(
        symbol="BTC-USD",
        side=Side.BUY,
        order_type=OrderType.LIMIT,
        size=0.1,
        price=200.0,
    )

    engine.validate_order(
        balance=Balance(equity_usd=1_000.0, free_collateral_usd=1_000.0),
        position=Position(symbol="BTC-USD", size=0.1, entry_price=190.0),
        intent=intent,
        mark_price=200.0,
        open_positions=1,
        spread_bps=1.0,
        bid_size=1_000.0,
        ask_size=1_000.0,
    )


def test_risk_blocks_market_entry_orders() -> None:
    engine = RiskEngine(
        RiskConfig(
            max_leverage=12.0,
            max_position_notional_usd=1_000.0,
            max_margin_per_trade_usd=200.0,
            max_daily_loss_pct=1.5,
            max_trade_risk_pct=0.2,
            max_open_positions=1,
            cooldown_seconds=30,
            max_spread_bps=8.0,
            min_top_depth=500.0,
        )
    )
    intent = OrderIntent(
        symbol="BTC-USD",
        side=Side.BUY,
        order_type=OrderType.MARKET,
        size=0.01,
        price=None,
    )

    try:
        engine.validate_order(
            balance=Balance(equity_usd=1_000.0, free_collateral_usd=1_000.0),
            position=Position(symbol="BTC-USD"),
            intent=intent,
            mark_price=50_000.0,
            open_positions=0,
            spread_bps=1.0,
            bid_size=1_000.0,
            ask_size=1_000.0,
        )
    except RiskViolation as exc:
        assert "Market entries are disabled" in str(exc)
    else:
        assert False, "Expected RiskViolation"
