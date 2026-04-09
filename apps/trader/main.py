from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import typer
from dotenv import load_dotenv

from hydra_scalp.adapters.dydx.adapter import DydxAdapterBundle
from hydra_scalp.adapters.dydx.client import DydxNetworkConfig
from hydra_scalp.adapters.dydx.parsing import extract_funding_snapshot, extract_top_of_book, normalize_fill, normalize_trades
from hydra_scalp.adapters.dydx.sdk import DydxCredentials
from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.events import Event, EventType
from hydra_scalp.core.execution import ExecutionService
from hydra_scalp.core.funding import FundingAwareExecutionPolicy, FundingPolicyConfig
from hydra_scalp.core.inventory import InventoryLedger
from hydra_scalp.core.market_data import MarketDataWindow
from hydra_scalp.core.models import (
    MarketStats,
    OrderIntent,
    OrderState,
    OrderStatus,
    OrderType,
    Position,
    Side,
)
from hydra_scalp.core.portfolio import Portfolio
from hydra_scalp.core.reconciliation import ReconciliationConfig, ReconciliationService
from hydra_scalp.core.recording import JsonlEventRecorder, ReplayMarketDataStream
from hydra_scalp.core.risk import RiskConfig, RiskEngine, RiskViolation
from hydra_scalp.core.session_guard import SessionGuard, SessionGuardConfig
from hydra_scalp.core.state import BotState, BotStateMachine, StateTransitionError
from hydra_scalp.core.telemetry import TelemetryStore, TradeTelemetry
from hydra_scalp.infra.config import load_settings
from hydra_scalp.infra.logging import configure_logging, get_logger
from hydra_scalp.infra.persistence import build_engine
from hydra_scalp.strategies.maker_scalp import MakerScalpConfig, MakerScalpStrategy

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env", override=True)

app = typer.Typer(add_completion=False)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _compute_entry_size(
    *,
    equity_usd: float,
    free_collateral_usd: float,
    price: float,
    max_trade_risk_pct: float,
    stop_loss_bps: float,
    max_leverage: float,
    max_position_notional_usd: float,
) -> float:
    if price <= 0 or stop_loss_bps <= 0 or max_trade_risk_pct <= 0:
        return 0.0
    stop_distance_usd = price * (stop_loss_bps / 10_000)
    if stop_distance_usd <= 0:
        return 0.0
    risk_budget_usd = equity_usd * max_trade_risk_pct
    risk_sized_notional = (risk_budget_usd / stop_distance_usd) * price
    capped_notional = min(
        risk_sized_notional,
        free_collateral_usd,
        equity_usd * max_leverage,
        max_position_notional_usd,
    )
    return max(capped_notional, 0.0) / price


def _anchor_entry_price(*, side: Side, bid: float, ask: float, mid: float, max_entry_offset_bps: float) -> float:
    if bid <= 0 or ask <= 0 or mid <= 0:
        return 0.0
    offset = mid * (max_entry_offset_bps / 10_000)
    if side == Side.BUY:
        return max(bid, mid - offset)
    return min(ask, mid + offset)


def _take_profit_price(*, side: Side, fill_price: float, take_profit_bps: float) -> float:
    if fill_price <= 0 or take_profit_bps <= 0:
        return 0.0
    if side == Side.BUY:
        return fill_price * (1 + (take_profit_bps / 10_000))
    return fill_price * (1 - (take_profit_bps / 10_000))


def _stop_loss_price(*, side: Side, fill_price: float, stop_loss_bps: float) -> float:
    if fill_price <= 0 or stop_loss_bps <= 0:
        return 0.0
    if side == Side.BUY:
        return fill_price * (1 - (stop_loss_bps / 10_000))
    return fill_price * (1 + (stop_loss_bps / 10_000))


def _roi_target_price(*, side: Side, fill_price: float, roi: float, leverage: float) -> float:
    if fill_price <= 0 or roi <= 0 or leverage <= 0:
        return 0.0
    move = roi / leverage
    if side == Side.BUY:
        return fill_price * (1 + move)
    return fill_price * (1 - move)


def _split_take_profit_sizes(qty: float) -> tuple[float, float]:
    tp1_qty = qty / 2
    tp2_qty = max(qty - tp1_qty, 0.0)
    return tp1_qty, tp2_qty


def _spread_bps(*, bid: float, ask: float) -> float:
    mid = (bid + ask) / 2
    if bid <= 0 or ask <= 0 or mid <= 0:
        return 0.0
    return ((ask - bid) / mid) * 10_000


def _assert_runtime_guardrails(settings: object) -> None:
    if settings.runtime.margin_mode.lower() != "isolated":
        raise RiskViolation("Runtime must use isolated margin.")
    if settings.risk.max_leverage > 15:
        raise RiskViolation("Max leverage must be 15x or lower.")
    if len(settings.exchange.symbols) != 1:
        raise RiskViolation("Exactly one symbol must be configured for live trading.")


def _order_dedupe_key(symbol: str, side: Side, price: float, size: float) -> tuple[str, str, int, int]:
    return (
        symbol,
        side.value,
        round(price * 10),
        round(size * 100_000_000),
    )


def _expire_stale_same_side_orders(
    portfolio: Portfolio,
    *,
    symbol: str,
    side: Side,
    now: datetime,
    stale_after_seconds: float,
) -> list[OrderState]:
    expired: list[OrderState] = []
    for order in portfolio.orders.values():
        if (
            order.symbol != symbol
            or order.side != side
            or order.reduce_only
            or not order.is_open
        ):
            continue
        if (now - order.updated_at).total_seconds() < stale_after_seconds:
            continue
        order.status = OrderStatus.EXPIRED
        order.updated_at = now
        expired.append(order)
    return expired


@app.command()
def main(config: str = typer.Option("configs/config.example.yaml", "--config")) -> None:
    asyncio.run(_run(config))


async def _run(config: str) -> None:
    settings = load_settings(config)
    configure_logging(os.getenv("HYDRA_LOG_LEVEL", "INFO"))
    log = get_logger(__name__)
    _assert_runtime_guardrails(settings)

    risk = RiskEngine(
        RiskConfig(
            max_leverage=settings.risk.max_leverage,
            max_position_notional_usd=settings.risk.max_position_notional_usd,
            max_margin_per_trade_usd=settings.risk.max_margin_per_trade_usd,
            max_daily_loss_pct=settings.risk.max_daily_loss_pct,
            max_trade_risk_pct=settings.risk.max_trade_risk_pct,
            max_open_positions=settings.risk.max_open_positions,
            cooldown_seconds=settings.risk.cooldown_seconds,
            max_spread_bps=settings.risk.max_spread_bps,
            min_top_depth=settings.risk.min_top_depth,
        )
    )
    risk.assert_can_trade(settings.runtime.live_mode, os.getenv("HYDRA_LIVE_ACK"))

    network = DydxNetworkConfig(
        indexer_rest_url=settings.exchange.indexer_rest_url,
        indexer_ws_url=settings.exchange.indexer_ws_url,
        node_grpc_url=settings.exchange.node_grpc_url,
        symbol=settings.exchange.symbol,
        use_testnet=settings.exchange.use_testnet,
    )

    credentials = DydxCredentials(
        address=settings.dydx_auth.address,
        subaccount_number=settings.dydx_auth.subaccount_number,
        mnemonic=settings.dydx_auth.mnemonic,
        private_key_hex=settings.dydx_auth.private_key_hex,
    )
    credentials.order_mode = settings.dydx_auth.order_mode
    credentials.short_term_good_til_blocks = settings.dydx_auth.short_term_good_til_blocks
    credentials.stateful_good_til_seconds = settings.dydx_auth.stateful_good_til_seconds
    if settings.runtime.live_mode and not credentials.is_configured:
        raise RiskViolation("Live mode requires configured dYdX credentials.")

    db_url = settings.persistence.db_url or "sqlite+aiosqlite:///hydra_scalp.db"
    await build_engine(db_url)

    bus = EventBus()
    if settings.recording.enabled and settings.recording.path:
        JsonlEventRecorder(settings.recording.path).attach(bus)
        print(f"RECORDER ATTACHED -> {settings.recording.path}")

    adapter = DydxAdapterBundle(
        network=network,
        credentials=credentials,
        bus=bus,
        live_mode=settings.runtime.live_mode,
        symbols=settings.exchange.symbols,
        full_node_enabled=settings.full_node_stream.enabled,
        full_node_transport=settings.full_node_stream.transport,
        full_node_websocket_url=settings.full_node_stream.websocket_url or None,
    )
    try:
        await adapter.trading.warm_market_cache(settings.exchange.symbols)
    except Exception as exc:
        log.warning("market_metadata_warm_failed", symbols=settings.exchange.symbols, error=str(exc))

    execution = ExecutionService(adapter.trading)
    portfolio = Portfolio(
        initial_equity_usd=settings.risk.starting_equity_usd,
        initial_free_collateral_usd=settings.risk.starting_free_collateral_usd,
    )
    state = BotStateMachine()
    inventory = InventoryLedger()
    session_guard = SessionGuard(
        SessionGuardConfig(
            max_consecutive_losses=settings.risk.max_consecutive_losses,
            max_order_failures=settings.risk.max_order_failures,
            max_data_staleness_ms=settings.risk.max_data_staleness_ms,
            max_protection_failures=settings.risk.max_protection_failures,
        )
    )
    telemetry = TelemetryStore()
    market_window = MarketDataWindow(settings.exchange.symbol)
    strategy = MakerScalpStrategy(
        MakerScalpConfig(**settings.strategy.maker_scalp.model_dump())
    )
    funding_policy = FundingAwareExecutionPolicy(
        FundingPolicyConfig(**settings.funding.model_dump(exclude={"enabled"}))
    )
    funding_enabled = settings.funding.enabled
    recent_order_attempts: dict[tuple[str, str, int, int], datetime] = {}
    protected_fill_keys: set[str] = set()
    cooldown_until: datetime | None = None
    latest_stats = market_window.snapshot()
    open_trade_context: dict[str, object] | None = None
    reconciliation = ReconciliationService(
        account=adapter.account,
        portfolio=portfolio,
        bus=bus,
        config=ReconciliationConfig(**settings.reconciliation.model_dump(exclude={"enabled"})),
        symbol=settings.exchange.symbol,
    )
    reconciliation.attach()

    async def on_funding(event: Event) -> None:
        snap = extract_funding_snapshot(settings.exchange.symbol, event.payload)
        if snap is None and isinstance(event.payload, dict):
            snap = extract_funding_snapshot(
                settings.exchange.symbol, {"contents": event.payload}
            )
        if snap is None:
            return

        funding_policy.update(snap)
        log.info(
            "funding_snapshot",
            symbol=snap.symbol,
            next_funding_rate=snap.next_funding_rate,
            next_funding_at=snap.next_funding_at.isoformat()
            if snap.next_funding_at
            else None,
        )

    async def on_market(event: Event) -> None:
        if not isinstance(event.payload, dict):
            return
        adapter.trading.prime_market(settings.exchange.symbol, event.payload)

    async def _submit_local_order(
        intent: OrderIntent,
        *,
        signal_reason: str,
        log_event: str,
    ) -> dict | None:
        state = OrderState(
            client_order_id=intent.client_order_id,
            symbol=intent.symbol,
            side=intent.side,
            order_type=intent.order_type,
            size=intent.size,
            price=intent.price,
            status=OrderStatus.NEW,
            reduce_only=intent.reduce_only,
            post_only=intent.post_only,
        )
        portfolio.apply_order_state(state)

        await bus.publish(
            Event(
                event_type=EventType.ORDER_STATE,
                payload={
                    "client_order_id": state.client_order_id,
                    "symbol": state.symbol,
                    "side": state.side.value,
                    "type": state.order_type.value,
                    "size": state.size,
                    "price": state.price,
                    "status": state.status.value,
                    "reduce_only": state.reduce_only,
                },
                source="trader.local",
            )
        )

        try:
            resp = await execution.submit(intent)
        except Exception as exc:
            state.status = OrderStatus.REJECTED
            portfolio.apply_order_state(state)
            await bus.publish(
                Event(
                    event_type=EventType.ORDER_STATE,
                    payload={
                        "client_order_id": state.client_order_id,
                        "symbol": state.symbol,
                        "side": state.side.value,
                        "type": state.order_type.value,
                        "size": state.size,
                        "price": state.price,
                        "status": state.status.value,
                        "reduce_only": state.reduce_only,
                    },
                    source="trader.local",
                )
            )
            log.warning("order_submit_failed", symbol=intent.symbol, error=str(exc), reduce_only=intent.reduce_only)
            session_guard.record_order_failure()
            return None
        await bus.publish(
            Event(
                event_type=EventType.ORDER_ACK,
                payload=resp
                | {
                    "client_order_id": intent.client_order_id,
                    "symbol": intent.symbol,
                },
                source="execution",
            )
        )
        log.info(log_event, response=resp, signal=signal_reason)
        return resp

    async def _set_state(new_state: BotState) -> None:
        try:
            state.transition(new_state)
        except StateTransitionError as exc:
            log.warning("state_transition_blocked", error=str(exc), current=state.state.value, requested=new_state.value)
            raise

    async def _emergency_flatten(symbol: str, *, reason: str) -> None:
        position = portfolio.positions.get(symbol)
        if position is None or not position.is_open:
            return
        side = Side.SELL if position.size > 0 else Side.BUY
        await _set_state(BotState.EXIT_PENDING)
        flatten_intent = OrderIntent(
            symbol=symbol,
            side=side,
            order_type=OrderType.MARKET,
            size=abs(position.size),
            price=None,
            strategy="emergency_flatten",
            client_order_id=str(uuid4()),
            reduce_only=True,
            post_only=False,
        )
        resp = await _submit_local_order(
            flatten_intent,
            signal_reason=reason,
            log_event="emergency_flatten_submitted",
        )
        inventory.clear_protection(symbol)
        telemetry.record_event({"event": "emergency_flatten", "symbol": symbol, "reason": reason, "response": resp})

    async def _cancel_protection_orders(symbol: str) -> None:
        snap = inventory.snapshot(symbol)
        if snap.lot is None:
            return
        for client_order_id in (snap.lot.stop_order_id, snap.lot.tp1_order_id, snap.lot.tp2_order_id):
            if not client_order_id:
                continue
            try:
                await execution.cancel(client_order_id=client_order_id, symbol=symbol)
            except Exception as exc:
                session_guard.record_protection_failure()
                log.warning("protection_cancel_failed", symbol=symbol, client_order_id=client_order_id, error=str(exc))
                await _emergency_flatten(symbol, reason="protection_cancel_failed")
                await _set_state(BotState.HALTED)
                raise
        inventory.clear_protection(symbol)

    async def _ensure_protection(fill_key: str, fill: object, *, force: bool = False) -> None:
        if fill_key in protected_fill_keys:
            return
        if not force and bool(fill.raw.get("reduceOnly") or fill.raw.get("reduce_only")):
            return
        position = portfolio.positions.get(fill.symbol)
        if position is None or not position.is_open:
            return
        existing = inventory.snapshot(fill.symbol)
        if existing.protection_ok:
            await _cancel_protection_orders(fill.symbol)

        current_lot = existing.lot
        if current_lot is not None and current_lot.tp1_hit:
            stop_price = position.entry_price
            tp1_price = 0.0
            tp2_price = current_lot.tp2_price
            tp1_qty = 0.0
            tp2_qty = abs(position.size)
        else:
            stop_price = _stop_loss_price(
                side=fill.side,
                fill_price=fill.price,
                stop_loss_bps=settings.risk.stop_loss_bps,
            )
            tp1_price = _roi_target_price(
                side=fill.side,
                fill_price=fill.price,
                roi=0.08,
                leverage=settings.risk.max_leverage,
            )
            tp2_price = _roi_target_price(
                side=fill.side,
                fill_price=fill.price,
                roi=0.12,
                leverage=settings.risk.max_leverage,
            )
            tp1_qty, tp2_qty = _split_take_profit_sizes(abs(position.size))
        if stop_price <= 0 or (tp1_price <= 0 and tp2_price <= 0):
            session_guard.record_protection_failure()
            await _emergency_flatten(fill.symbol, reason="invalid_bracket_prices")
            await _set_state(BotState.HALTED)
            return

        lot = inventory.sync_from_fill(
            fill=fill,
            position=position,
            leverage=settings.risk.max_leverage,
            stop_price=stop_price,
            tp1_price=tp1_price,
            tp2_price=tp2_price,
            tp1_qty=tp1_qty,
            tp2_qty=tp2_qty,
            strategy_tag=strategy.name,
            is_reduce_only=False,
        )

        stop_side = Side.SELL if fill.side == Side.BUY else Side.BUY
        tp_side = stop_side
        stop_intent = OrderIntent(
            symbol=fill.symbol,
            side=stop_side,
            order_type=OrderType.MARKET,
            size=abs(position.size),
            price=None,
            strategy=f"{strategy.name}_stop_loss",
            client_order_id=str(uuid4()),
            reduce_only=True,
            post_only=False,
        )
        tp1_intent = None if tp1_qty <= 0 or tp1_price <= 0 else OrderIntent(
            symbol=fill.symbol,
            side=tp_side,
            order_type=OrderType.LIMIT,
            size=tp1_qty,
            price=tp1_price,
            strategy=f"{strategy.name}_take_profit_1",
            client_order_id=str(uuid4()),
            reduce_only=True,
            post_only=True,
        )
        tp2_intent = None if tp2_qty <= 0 or tp2_price <= 0 else OrderIntent(
            symbol=fill.symbol,
            side=tp_side,
            order_type=OrderType.LIMIT,
            size=tp2_qty,
            price=tp2_price,
            strategy=f"{strategy.name}_take_profit_2",
            client_order_id=str(uuid4()),
            reduce_only=True,
            post_only=True,
        )

        stop_resp = await _submit_local_order(
            stop_intent,
            signal_reason=f"stop_loss_from_fill:{fill_key}",
            log_event="stop_loss_submitted",
        )
        tp1_resp = None if tp1_intent is None else await _submit_local_order(
            tp1_intent,
            signal_reason=f"take_profit_1_from_fill:{fill_key}",
            log_event="take_profit_1_submitted",
        )
        tp2_resp = None if tp2_intent is None else await _submit_local_order(
            tp2_intent,
            signal_reason=f"take_profit_2_from_fill:{fill_key}",
            log_event="take_profit_2_submitted",
        )
        if stop_resp is None or (tp1_intent is not None and tp1_resp is None) or (tp2_intent is not None and tp2_resp is None):
            session_guard.record_protection_failure()
            inventory.clear_protection(fill.symbol)
            await _emergency_flatten(fill.symbol, reason="protection_attach_failed")
            await _set_state(BotState.HALTED)
            return

        inventory.attach_protection(
            fill.symbol,
            stop_order_id=stop_intent.client_order_id,
            tp1_order_id="" if tp1_intent is None else tp1_intent.client_order_id,
            tp2_order_id=None if tp2_intent is None else tp2_intent.client_order_id,
        )
        protected_fill_keys.add(fill_key)
        telemetry.record_event(
            {
                "event": "protection_attached",
                "symbol": fill.symbol,
                "lot_id": lot.lot.lot_id if lot.lot else "",
                "stop_price": stop_price,
                "tp1_price": tp1_price,
                "tp2_price": tp2_price,
            }
        )
        await _set_state(BotState.POSITION_OPEN)

    async def on_fill(event: Event) -> None:
        nonlocal open_trade_context
        nonlocal cooldown_until
        fill = normalize_fill(event.payload)
        if fill is None or fill.size <= 0 or fill.price <= 0:
            return
        payload = event.payload if isinstance(event.payload, dict) else {}
        fill_key = fill.fill_id or f"{fill.client_order_id}:{fill.ts.isoformat()}:{fill.size}:{fill.price}"
        prior_realized = portfolio.realized_pnl_usd
        position = portfolio.apply_fill(fill)
        is_reduce_only = bool(payload.get("reduceOnly") or payload.get("reduce_only"))
        if is_reduce_only:
            snap = inventory.snapshot(fill.symbol)
            lot = snap.lot
            if lot is not None:
                tp1_hit = (
                    (lot.side == Side.BUY.value and fill.price >= lot.tp1_price > 0)
                    or (lot.side == Side.SELL.value and fill.price <= lot.tp1_price > 0)
                )
                if tp1_hit:
                    inventory.mark_tp1_hit(fill.symbol)
            inventory.sync_from_fill(
                fill=fill,
                position=position,
                leverage=settings.risk.max_leverage,
                stop_price=0.0,
                tp1_price=0.0,
                tp2_price=0.0,
                tp1_qty=0.0,
                tp2_qty=0.0,
                strategy_tag=strategy.name,
                is_reduce_only=True,
            )
            realized_delta = portfolio.realized_pnl_usd - prior_realized
            session_guard.record_trade_outcome(realized_delta)
            if position.is_open:
                await _ensure_protection(fill_key=f"reprotect:{fill_key}", fill=fill, force=True)
                await _set_state(BotState.POSITION_OPEN)
            else:
                if open_trade_context is not None:
                    hold_seconds = max((_utcnow() - open_trade_context["entry_ts"]).total_seconds(), 0.0)
                    telemetry.record_trade(
                        TradeTelemetry(
                            symbol=fill.symbol,
                            state=str(open_trade_context.get("state", "")),
                            spread_bps=float(open_trade_context.get("spread_bps", 0.0)),
                            bid_size=float(open_trade_context.get("bid_size", 0.0)),
                            ask_size=float(open_trade_context.get("ask_size", 0.0)),
                            expected_move_bps=float(open_trade_context.get("expected_move_bps", 0.0)),
                            entry_reason=str(open_trade_context.get("entry_reason", "")),
                            exit_reason="reduce_only_exit",
                            regime=str(open_trade_context.get("regime", "")),
                            setup=str(open_trade_context.get("setup", "")),
                            trigger=str(open_trade_context.get("trigger", "")),
                            maker_entry=True,
                            actual_fee_usd=fill.fee_usd,
                            realized_pnl_usd=realized_delta,
                            realized_pnl_net_usd=realized_delta - fill.fee_usd,
                            hold_seconds=hold_seconds,
                            tp1_hit=bool(lot.tp1_hit if lot else False),
                            tp2_hit=bool((lot.tp1_hit if lot else False) and realized_delta > 0),
                        )
                    )
                    open_trade_context = None
                cooldown_until = _utcnow() + timedelta(seconds=settings.risk.cooldown_seconds)
                await _set_state(BotState.COOLDOWN)
            return

        await _ensure_protection(fill_key, fill)

    async def on_trade(event: Event) -> None:
        nonlocal latest_stats
        for trade in normalize_trades(settings.exchange.symbol, event.payload):
            latest_stats = market_window.update_trade(trade)

    async def on_orderbook(event: Event) -> None:
        nonlocal cooldown_until
        nonlocal latest_stats
        nonlocal open_trade_context
        top = extract_top_of_book(settings.exchange.symbol, event.payload)
        if top is None:
            return
        latest_stats = market_window.update_orderbook(top)
        staleness_ms = max(int((_utcnow() - top.ts).total_seconds() * 1000), 0)
        session_guard.update_staleness(staleness_ms)
        if session_guard.should_halt():
            await _set_state(BotState.HALTED)
            log.warning("session_halted", reason="guardrail_triggered", stats=session_guard.stats)
            return
        if state.halted:
            return
        if portfolio.positions.get(top.symbol, Position(symbol=top.symbol)).is_open:
            if state.state not in {BotState.POSITION_OPEN, BotState.EXIT_PENDING}:
                await _set_state(BotState.POSITION_OPEN)
            return
        if any(
            order.symbol == top.symbol and order.is_open and not order.reduce_only
            for order in portfolio.orders.values()
        ):
            if state.state != BotState.ENTRY_PENDING:
                await _set_state(BotState.ENTRY_PENDING)
            return
        if state.state == BotState.COOLDOWN:
            if cooldown_until is not None and _utcnow() >= cooldown_until:
                cooldown_until = None
                await _set_state(BotState.SCANNING)
            else:
                return
        if state.state == BotState.SCANNING:
            pass
        else:
            await _set_state(BotState.SCANNING)

        signal = strategy.on_orderbook(top, latest_stats)
        if not signal:
            return

        if inventory.has_open_lot(top.symbol):
            log.info("order_blocked_existing_lot", symbol=top.symbol)
            return

        if not adapter.trading.has_market(top.symbol):
            log.info("order_blocked_market_unprimed", symbol=top.symbol)
            return

        side = Side.BUY if signal.action.value == "ENTER_LONG" else Side.SELL
        price = _anchor_entry_price(
            side=side,
            bid=top.bid,
            ask=top.ask,
            mid=top.mid,
            max_entry_offset_bps=settings.risk.max_entry_offset_bps,
        )
        if price <= 0:
            log.warning("order_blocked_invalid_price", symbol=top.symbol, side=side.value)
            return
        size = _compute_entry_size(
            equity_usd=portfolio.balance.equity_usd,
            free_collateral_usd=portfolio.balance.free_collateral_usd,
            price=price,
            max_trade_risk_pct=settings.risk.max_trade_risk_pct,
            stop_loss_bps=settings.risk.stop_loss_bps,
            max_leverage=settings.risk.max_leverage,
            max_position_notional_usd=settings.risk.max_position_notional_usd,
        )
        if size <= 0:
            log.warning(
                "order_blocked_zero_size",
                symbol=top.symbol,
                price=price,
                equity_usd=portfolio.balance.equity_usd,
                free_collateral_usd=portfolio.balance.free_collateral_usd,
            )
            return

        intent = OrderIntent(
            symbol=top.symbol,
            side=side,
            order_type=OrderType.LIMIT,
            size=size,
            price=price,
            strategy=strategy.name,
            client_order_id=str(uuid4()),
            post_only=True,
        )
        dedupe_key = _order_dedupe_key(intent.symbol, intent.side, price, size)
        now = _utcnow()
        expires_before = now - timedelta(seconds=2)
        expired_keys = [key for key, ts in recent_order_attempts.items() if ts < expires_before]
        for key in expired_keys:
            recent_order_attempts.pop(key, None)
        if dedupe_key in recent_order_attempts:
            log.info("order_blocked_duplicate_signal", symbol=intent.symbol, side=intent.side.value, price=price)
            return
        recent_order_attempts[dedupe_key] = now

        position = portfolio.positions.get(top.symbol, Position(symbol=top.symbol))
        stale_order_seconds = max(
            settings.risk.same_side_reentry_seconds,
            (settings.strategy.maker_scalp.order_ttl_ms / 1000) + 5,
        )
        stale_orders = _expire_stale_same_side_orders(
            portfolio,
            symbol=top.symbol,
            side=side,
            now=now,
            stale_after_seconds=stale_order_seconds,
        )
        for stale in stale_orders:
            try:
                await execution.cancel(client_order_id=stale.client_order_id, symbol=stale.symbol)
            except Exception as exc:
                session_guard.record_order_failure()
                log.warning(
                    "stale_order_cancel_failed",
                    symbol=stale.symbol,
                    client_order_id=stale.client_order_id,
                    error=str(exc),
                )
                await _set_state(BotState.HALTED)
                return
            await bus.publish(
                Event(
                    event_type=EventType.ORDER_STATE,
                    payload={
                        "client_order_id": stale.client_order_id,
                        "symbol": stale.symbol,
                        "side": stale.side.value,
                        "type": stale.order_type.value,
                        "size": stale.size,
                        "price": stale.price,
                        "status": stale.status.value,
                    },
                    source="trader.local",
                )
            )
            log.info(
                "order_state_expired_locally",
                symbol=stale.symbol,
                side=stale.side.value,
                client_order_id=stale.client_order_id,
            )
        if funding_enabled:
            decision = funding_policy.evaluate_entry(
                intent=intent,
                expected_edge_bps=signal.expected_edge_bps,
                position=position,
            )
            if not decision.allowed:
                log.info(
                    "order_blocked_funding",
                    reason=decision.reason,
                    required_edge_bps=decision.required_edge_bps,
                    funding_cost_bps=decision.funding_cost_bps,
                )
                return

        try:
            risk.validate_order(
                balance=portfolio.balance,
                position=position,
                intent=intent,
                mark_price=top.mid,
                open_positions=sum(
                    1 for p in portfolio.positions.values() if p.is_open
                ),
                spread_bps=_spread_bps(bid=top.bid, ask=top.ask),
                bid_size=top.bid_size,
                ask_size=top.ask_size,
            )
        except RiskViolation as exc:
            log.warning("order_blocked", reason=str(exc))
            return

        await _set_state(BotState.ENTRY_PENDING)
        telemetry.record_event(
            {
                "event": "entry_attempt",
                "symbol": top.symbol,
                "state": state.state.value,
                "spread_bps": _spread_bps(bid=top.bid, ask=top.ask),
                "bid_size": top.bid_size,
                "ask_size": top.ask_size,
                "expected_move_bps": signal.expected_edge_bps,
                "regime": signal.regime,
                "setup": signal.setup,
                "trigger": signal.trigger,
                "reason": signal.reason,
            }
        )
        open_trade_context = {
            "state": state.state.value,
            "spread_bps": _spread_bps(bid=top.bid, ask=top.ask),
            "bid_size": top.bid_size,
            "ask_size": top.ask_size,
            "expected_move_bps": signal.expected_edge_bps,
            "entry_reason": signal.reason,
            "regime": signal.regime,
            "setup": signal.setup,
            "trigger": signal.trigger,
            "entry_ts": _utcnow(),
        }
        resp = await _submit_local_order(intent, signal_reason=signal.reason, log_event="order_submitted")
        if resp is None:
            await _set_state(BotState.HALTED)
            return

    bus.subscribe(EventType.MARKET, on_market)
    bus.subscribe(EventType.FUNDING, on_funding)
    bus.subscribe(EventType.FILL, on_fill)
    bus.subscribe(EventType.TRADE, on_trade)
    bus.subscribe(EventType.ORDERBOOK, on_orderbook)

    log.info(
        "trader_started",
        venue=settings.exchange.venue,
        network=settings.exchange.network,
        live_mode=settings.runtime.live_mode,
        symbol=settings.exchange.symbol,
        replay=settings.replay.enabled,
        recording=settings.recording.enabled,
        full_node_enabled=settings.full_node_stream.enabled,
        reconciliation_enabled=settings.reconciliation.enabled,
    )

    if settings.replay.enabled and settings.replay.path:
        log.info("replay_stream_starting", path=settings.replay.path)
        await ReplayMarketDataStream(
            bus,
            settings.replay.path,
            speed=settings.replay.speed,
            loop=settings.replay.loop,
        ).stream()
        return

    async def run_task(name: str, awaitable: object) -> None:
        log.info("task_starting", task=name)
        try:
            await awaitable
            raise RuntimeError(f"Task {name} returned unexpectedly.")
        except asyncio.CancelledError:
            log.info("task_cancelled", task=name)
            raise
        except Exception as exc:
            log.error("task_failed", task=name, error=str(exc))
            raise

    tasks = {
        asyncio.create_task(run_task("market_data", adapter.market_data.stream()), name="market_data"),
        asyncio.create_task(run_task("private_stream", adapter.private_stream.run()), name="private_stream"),
    }

    if settings.full_node_stream.enabled:
        tasks.add(asyncio.create_task(run_task("full_node", adapter.full_node.run()), name="full_node"))

    if settings.reconciliation.enabled:
        tasks.add(
            asyncio.create_task(run_task("reconciliation", reconciliation.run()), name="reconciliation")
        )

    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in done:
            exc = task.exception()
            if exc is not None:
                raise exc
        raise RuntimeError("Trader runtime exited without an exception.")
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if settings.telemetry.enabled and settings.telemetry.export_dir:
            telemetry.export(settings.telemetry.export_dir)
        await adapter.account.rest.close()


if __name__ == "__main__":
    app()
