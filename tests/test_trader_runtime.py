from __future__ import annotations

from datetime import datetime, timezone
from textwrap import dedent

import pytest

from apps.trader.main import (
    _assert_runtime_guardrails,
    _anchor_entry_price,
    _compute_entry_size,
    _expire_stale_same_side_orders,
    _order_dedupe_key,
    _stop_loss_price,
    _spread_bps,
    _take_profit_price,
    _run,
)
from hydra_scalp.infra.config import load_settings
from hydra_scalp.adapters.dydx.trading import _extract_tx_error
from hydra_scalp.core.models import OrderState, OrderStatus, OrderType, Side
from hydra_scalp.core.portfolio import Portfolio
from hydra_scalp.core.risk import RiskViolation


def test_compute_entry_size_uses_fixed_risk_budget_before_leverage() -> None:
    size = _compute_entry_size(
        equity_usd=100.0,
        free_collateral_usd=1_000.0,
        price=50_000.0,
        max_trade_risk_pct=0.01,
        stop_loss_bps=20.0,
        max_leverage=5.0,
        max_position_notional_usd=1_000.0,
    )

    assert size == 0.01


def test_compute_entry_size_respects_notional_cap_after_risk_sizing() -> None:
    size = _compute_entry_size(
        equity_usd=100.0,
        free_collateral_usd=1_000.0,
        price=50_000.0,
        max_trade_risk_pct=0.02,
        stop_loss_bps=20.0,
        max_leverage=5.0,
        max_position_notional_usd=150.0,
    )

    assert size == 0.003


def test_order_dedupe_key_collapses_near_identical_attempts() -> None:
    left = _order_dedupe_key("BTC-USD", Side.BUY, 68121.01, 0.0012345678)
    right = _order_dedupe_key("BTC-USD", Side.BUY, 68121.04, 0.00123456779)

    assert left == right


def test_anchor_entry_price_keeps_buy_near_mid_when_book_is_wide() -> None:
    price = _anchor_entry_price(
        side=Side.BUY,
        bid=68_072.0,
        ask=72_198.0,
        mid=70_135.0,
        max_entry_offset_bps=20.0,
    )

    assert price == pytest.approx(69_994.73)


def test_anchor_entry_price_keeps_sell_near_mid_when_book_is_wide() -> None:
    price = _anchor_entry_price(
        side=Side.SELL,
        bid=68_072.0,
        ask=72_198.0,
        mid=70_135.0,
        max_entry_offset_bps=20.0,
    )

    assert price == pytest.approx(70_275.27)


def test_take_profit_price_targets_profit_for_long_fill() -> None:
    assert _take_profit_price(side=Side.BUY, fill_price=70_000.0, take_profit_bps=18.0) == pytest.approx(70_126.0)


def test_take_profit_price_targets_profit_for_short_fill() -> None:
    assert _take_profit_price(side=Side.SELL, fill_price=70_000.0, take_profit_bps=18.0) == pytest.approx(69_874.0)


def test_stop_loss_price_targets_risk_for_long_fill() -> None:
    assert _stop_loss_price(side=Side.BUY, fill_price=70_000.0, stop_loss_bps=40.0) == pytest.approx(69_720.0)


def test_spread_bps_returns_book_spread_in_basis_points() -> None:
    assert _spread_bps(bid=100.0, ask=100.1) == pytest.approx(9.99500249875)


def test_extract_tx_error_returns_none_for_successful_tx() -> None:
    tx = 'tx_response { txhash: "abc" raw_log: "[]" }'

    assert _extract_tx_error(tx) is None


def test_extract_tx_error_parses_nonzero_tx_code() -> None:
    tx = 'tx_response { txhash: "abc" codespace: "clob" code: 9003 raw_log: "reduce only disabled" }'

    assert _extract_tx_error(tx) == "clob:9003:reduce only disabled"


def test_expire_stale_same_side_orders_marks_old_working_order_expired() -> None:
    portfolio = Portfolio()
    stale_ts = datetime(2026, 4, 7, 23, 0, 0, tzinfo=timezone.utc)
    fresh_ts = datetime(2026, 4, 7, 23, 0, 20, tzinfo=timezone.utc)
    portfolio.apply_order_state(
        OrderState(
            client_order_id="stale-buy",
            symbol="BTC-USD",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            size=0.1,
            price=50_000.0,
            status=OrderStatus.OPEN,
            ts=stale_ts,
            updated_at=stale_ts,
        )
    )
    portfolio.apply_order_state(
        OrderState(
            client_order_id="fresh-sell",
            symbol="BTC-USD",
            side=Side.SELL,
            order_type=OrderType.LIMIT,
            size=0.1,
            price=50_100.0,
            status=OrderStatus.OPEN,
            ts=fresh_ts,
            updated_at=fresh_ts,
        )
    )

    expired = _expire_stale_same_side_orders(
        portfolio,
        symbol="BTC-USD",
        side=Side.BUY,
        now=datetime(2026, 4, 7, 23, 0, 30, tzinfo=timezone.utc),
        stale_after_seconds=15,
    )

    assert [state.client_order_id for state in expired] == ["stale-buy"]
    assert portfolio.orders["stale-buy"].status == OrderStatus.EXPIRED
    assert portfolio.orders["fresh-sell"].status == OrderStatus.OPEN


def test_portfolio_accepts_starting_balance_override() -> None:
    portfolio = Portfolio(initial_equity_usd=100.0, initial_free_collateral_usd=80.0)

    assert portfolio.balance.equity_usd == 100.0
    assert portfolio.balance.free_collateral_usd == 80.0
    assert portfolio.balance.quote_balance_usd == 100.0


@pytest.mark.asyncio
async def test_run_rejects_live_mode_without_credentials(tmp_path) -> None:
    config_path = tmp_path / "live.yaml"
    db_path = tmp_path / "test.db"
    config_path.write_text(
        dedent(
            f"""
            app:
              name: hydra-scalp
              env: test

            runtime:
              live_mode: true
              mode: live
              event_loop: uvloop
              margin_mode: isolated

            exchange:
              venue: dydx
              network: testnet
              symbol: BTC-USD
              symbols:
                - BTC-USD
              indexer_rest_url: https://example.invalid/rest
              indexer_ws_url: wss://example.invalid/ws
              node_grpc_url: grpc.example.invalid:443
              use_testnet: true

            dydx_auth:
              address: ""
              subaccount_number: 0
              mnemonic: ""
              private_key_hex: ""

            risk:
              starting_equity_usd: 100.0
              starting_free_collateral_usd: 100.0
              stop_loss_bps: 25.0
              take_profit_bps: 50.0
              max_leverage: 1.0
              max_position_notional_usd: 100.0
              max_margin_per_trade_usd: 50.0
              max_daily_loss_pct: 1.0
              max_trade_risk_pct: 0.1
              max_open_positions: 1
              cooldown_seconds: 30
              same_side_reentry_seconds: 15
              max_spread_bps: 8.0
              min_top_depth: 500.0
              max_data_staleness_ms: 1500
              max_order_failures: 2
              max_consecutive_losses: 3
              max_protection_failures: 2

            strategy:
              name: maker_scalp
              maker_scalp:
                min_spread_bps: 3.0
                min_book_imbalance: 0.08
                max_realized_vol_bps: 12.0
                min_expected_edge_bps: 4.0
                order_ttl_ms: 1500
                time_stop_seconds: 20
                min_volume_1m: 10000.0
                min_atr_bps: 12.0
                max_atr_bps: 120.0
                min_delta_ratio_30s: 0.05
                trend_ema_spread_bps: 2.0
                maker_fee_bps: 0.5
                slippage_bps: 0.5
                edge_multiple: 3.0

            persistence:
              db_url: sqlite+aiosqlite:///{db_path}

            alerts:
              webhook_url: ""
              enabled: false

            supervisor:
              llm_enabled: false
              model: gpt-5.4

            telemetry:
              enabled: true
              export_dir: data/reports
            """
        )
    )

    with pytest.raises(RiskViolation, match="configured dYdX credentials"):
        await _run(str(config_path))


def test_runtime_guardrails_reject_cross_margin_and_multi_symbol(tmp_path) -> None:
    config_path = tmp_path / "guardrails.yaml"
    config_path.write_text(
        dedent(
            """
            app:
              name: hydra-scalp
              env: test

            runtime:
              live_mode: false
              mode: paper
              event_loop: uvloop
              margin_mode: cross

            exchange:
              venue: dydx
              network: testnet
              symbol: BTC-USD
              symbols:
                - BTC-USD
                - ETH-USD
              indexer_rest_url: https://example.invalid/rest
              indexer_ws_url: wss://example.invalid/ws
              node_grpc_url: grpc.example.invalid:443
              use_testnet: true

            risk:
              starting_equity_usd: 100.0
              starting_free_collateral_usd: 100.0
              stop_loss_bps: 25.0
              take_profit_bps: 50.0
              max_entry_offset_bps: 25.0
              max_leverage: 12.0
              max_position_notional_usd: 100.0
              max_margin_per_trade_usd: 50.0
              max_daily_loss_pct: 1.0
              max_trade_risk_pct: 0.1
              max_open_positions: 1
              cooldown_seconds: 30
              same_side_reentry_seconds: 15
              max_spread_bps: 8.0
              min_top_depth: 500.0
              max_data_staleness_ms: 1500
              max_order_failures: 2
              max_consecutive_losses: 3
              max_protection_failures: 2

            strategy:
              name: maker_scalp
              maker_scalp:
                min_spread_bps: 3.0
                min_book_imbalance: 0.08
                max_realized_vol_bps: 12.0
                min_expected_edge_bps: 4.0
                order_ttl_ms: 1500
                time_stop_seconds: 20
                min_volume_1m: 10000.0
                min_atr_bps: 12.0
                max_atr_bps: 120.0
                min_delta_ratio_30s: 0.05
                trend_ema_spread_bps: 2.0
                maker_fee_bps: 0.5
                slippage_bps: 0.5
                edge_multiple: 3.0

            persistence:
              db_url: sqlite+aiosqlite:///tmp/test.db

            alerts:
              webhook_url: ""
              enabled: false

            supervisor:
              llm_enabled: false
              model: gpt-5.4

            telemetry:
              enabled: true
              export_dir: data/reports
            """
        )
    )

    settings = load_settings(config_path)
    with pytest.raises(RiskViolation, match="isolated margin"):
        _assert_runtime_guardrails(settings)
