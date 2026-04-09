from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from hydra_scalp.adapters.dydx.account import DydxAccountClient
from hydra_scalp.adapters.dydx.parsing import (
    normalize_balance,
    normalize_fill,
    normalize_funding_payment_effective_at,
    normalize_order_state,
    normalize_position,
)
from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.events import Event, EventType
from hydra_scalp.core.models import Balance, Fill, OrderState, Position
from hydra_scalp.core.portfolio import Portfolio
from hydra_scalp.infra.logging import get_logger


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class ReconciliationConfig:
    interval_seconds: float = 5.0
    bootstrap_on_start: bool = True
    balance_tolerance_usd: float = 1.0
    position_size_tolerance: float = 1e-9
    position_price_tolerance: float = 1e-6
    order_size_tolerance: float = 1e-9
    fills_limit: int = 100
    open_orders_status: str = "OPEN"
    open_positions_status: str = "OPEN"


@dataclass(slots=True)
class RemoteState:
    balance: Balance | None = None
    positions: dict[str, Position] = field(default_factory=dict)
    orders: dict[str, OrderState] = field(default_factory=dict)
    fills: list[Fill] = field(default_factory=list)
    as_of: datetime = field(default_factory=utcnow)


class ReconciliationService:
    def __init__(
        self,
        *,
        account: DydxAccountClient,
        portfolio: Portfolio,
        bus: EventBus,
        config: ReconciliationConfig,
        symbol: str | None = None,
    ) -> None:
        self.account = account
        self.portfolio = portfolio
        self.bus = bus
        self.config = config
        self.symbol = symbol
        self.log = get_logger(__name__)
        self._seen_fills: set[str] = set()
        self._last_reconciled_at: datetime | None = None

    def attach(self) -> None:
        self.bus.subscribe(EventType.FILL, self._on_fill)
        self.bus.subscribe(EventType.ORDER_STATE, self._on_order_state)
        self.bus.subscribe(EventType.POSITION, self._on_position)
        self.bus.subscribe(EventType.BALANCE, self._on_balance)

    async def bootstrap(self) -> None:
        if not self.config.bootstrap_on_start or not self.account.credentials.address:
            return
        remote = await self.fetch_remote_state()
        self.apply_remote_state(remote, source="bootstrap")

    async def run(self) -> None:
        bootstrap_pending = self.config.bootstrap_on_start
        while True:
            try:
                if bootstrap_pending:
                    await self.bootstrap()
                    bootstrap_pending = False
                remote = await self.fetch_remote_state()
                drift = self.compare(remote)
                if drift:
                    self.apply_remote_state(remote, source="reconcile")
                    await self.bus.publish(
                        Event(
                            event_type=EventType.ALERT,
                            payload={"kind": "reconciliation_drift", "drift": drift},
                            source="reconciliation",
                        )
                    )
                await self.bus.publish(
                    Event(
                        event_type=EventType.RECONCILIATION,
                        payload={
                            "drift": drift,
                            "as_of": remote.as_of.isoformat(),
                        },
                        source="reconciliation",
                    )
                )
                self._last_reconciled_at = remote.as_of
            except Exception as exc:  # pragma: no cover - network path
                self.log.warning("reconciliation_failed", error=str(exc))
            await asyncio.sleep(self.config.interval_seconds)

    async def fetch_remote_state(self) -> RemoteState:
        state = RemoteState()
        balance_raw = await self.account.get_balance()
        state.balance = normalize_balance(balance_raw, fallback_symbol=self.symbol)

        if not self.account.credentials.address:
            return state

        address = self.account.credentials.address
        sub = self.account.credentials.subaccount_number

        positions_raw = await self.account.rest.get_subaccount_perpetual_positions(
            address,
            sub,
            status=self.config.open_positions_status,
        )
        for item in self._extract_collection(positions_raw, preferred_keys=("positions", "perpetualPositions")):
            pos = normalize_position(item)
            if pos is not None:
                state.positions[pos.symbol] = pos

        orders_raw = await self.account.rest.get_subaccount_orders(
            address,
            sub,
            status=self.config.open_orders_status,
            ticker=self.symbol,
            return_latest_orders=True,
        )
        for item in self._extract_collection(orders_raw, preferred_keys=("orders",)):
            order = normalize_order_state(item)
            if order is not None:
                state.orders[order.client_order_id] = order

        fills_raw = await self.account.rest.get_subaccount_fills(
            address,
            sub,
            ticker=self.symbol,
            limit=self.config.fills_limit,
        )
        for item in self._extract_collection(fills_raw, preferred_keys=("fills",)):
            fill = normalize_fill(item)
            if fill is not None:
                state.fills.append(fill)

        funding_raw = await self.account.rest.get_funding_payments(
            address,
            sub,
            ticker=self.symbol,
            limit=10,
        )
        last_effective = normalize_funding_payment_effective_at(funding_raw)
        if last_effective:
            state.as_of = last_effective
        return state

    def compare(self, remote: RemoteState) -> dict[str, Any]:
        drift: dict[str, Any] = {}

        if remote.balance is not None:
            eq_drift = abs(remote.balance.equity_usd - self.portfolio.balance.equity_usd)
            fc_drift = abs(remote.balance.free_collateral_usd - self.portfolio.balance.free_collateral_usd)
            if max(eq_drift, fc_drift) > self.config.balance_tolerance_usd:
                drift["balance"] = {
                    "local_equity": self.portfolio.balance.equity_usd,
                    "remote_equity": remote.balance.equity_usd,
                    "local_free_collateral": self.portfolio.balance.free_collateral_usd,
                    "remote_free_collateral": remote.balance.free_collateral_usd,
                }

        local_symbols = set(self.portfolio.positions)
        remote_symbols = set(remote.positions)
        all_symbols = local_symbols | remote_symbols
        position_drift: dict[str, Any] = {}
        for symbol in all_symbols:
            local = self.portfolio.positions.get(symbol, Position(symbol=symbol))
            other = remote.positions.get(symbol, Position(symbol=symbol))
            if abs(local.size - other.size) > self.config.position_size_tolerance or abs(local.entry_price - other.entry_price) > self.config.position_price_tolerance:
                position_drift[symbol] = {
                    "local_size": local.size,
                    "remote_size": other.size,
                    "local_entry": local.entry_price,
                    "remote_entry": other.entry_price,
                }
        if position_drift:
            drift["positions"] = position_drift

        local_open = {cid: order for cid, order in self.portfolio.orders.items() if order.is_open}
        remote_open = remote.orders
        if set(local_open) != set(remote_open):
            drift["orders"] = {
                "local_only": sorted(set(local_open) - set(remote_open)),
                "remote_only": sorted(set(remote_open) - set(local_open)),
            }
        else:
            order_drift: dict[str, Any] = {}
            for cid, local in local_open.items():
                other = remote_open[cid]
                if abs(local.filled_size - other.filled_size) > self.config.order_size_tolerance or local.status != other.status:
                    order_drift[cid] = {
                        "local_filled": local.filled_size,
                        "remote_filled": other.filled_size,
                        "local_status": local.status.value,
                        "remote_status": other.status.value,
                    }
            if order_drift:
                drift["orders"] = order_drift
        return drift

    def apply_remote_state(self, remote: RemoteState, *, source: str) -> None:
        if remote.balance is not None:
            self.portfolio.apply_balance(remote.balance)
        for order in remote.orders.values():
            self.portfolio.apply_order_state(order)
        for fill in sorted(remote.fills, key=lambda item: item.ts):
            fill_key = fill.fill_id or f"{fill.client_order_id}:{fill.ts.isoformat()}:{fill.size}:{fill.price}"
            if fill_key in self._seen_fills:
                continue
            self._seen_fills.add(fill_key)
            self.portfolio.apply_fill(fill)
        if remote.positions:
            self.portfolio.positions = dict(remote.positions)
        self.log.info(
            "reconciliation_applied",
            source=source,
            positions=len(remote.positions),
            orders=len(remote.orders),
            fills=len(remote.fills),
        )

    async def _on_fill(self, event: Event) -> None:
        fill = normalize_fill(event.payload)
        if fill is None:
            return
        fill_key = fill.fill_id or f"{fill.client_order_id}:{fill.ts.isoformat()}:{fill.size}:{fill.price}"
        self._seen_fills.add(fill_key)
        self.portfolio.apply_fill(fill)

    async def _on_order_state(self, event: Event) -> None:
        state = normalize_order_state(event.payload)
        if state is None:
            return
        self.portfolio.apply_order_state(state)

    async def _on_position(self, event: Event) -> None:
        position = normalize_position(event.payload)
        if position is None:
            return
        self.portfolio.apply_position(position)

    async def _on_balance(self, event: Event) -> None:
        balance = normalize_balance(event.payload, fallback_symbol=self.symbol)
        if balance is None:
            return
        self.portfolio.apply_balance(balance)

    @staticmethod
    def _extract_collection(payload: Any, preferred_keys: tuple[str, ...]) -> list[dict[str, Any]]:
        if not isinstance(payload, dict):
            return []
        for key in preferred_keys:
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
            if isinstance(value, dict):
                return [item for item in value.values() if isinstance(item, dict)]
        return []
