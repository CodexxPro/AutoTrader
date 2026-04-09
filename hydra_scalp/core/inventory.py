from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from hydra_scalp.core.models import Fill, Position, Side


@dataclass(slots=True)
class PositionLot:
    lot_id: str
    symbol: str
    side: str
    entry_price: float
    initial_qty: float
    qty: float
    notional: float
    leverage: float
    stop_price: float
    tp1_price: float
    tp2_price: float
    tp1_qty: float
    tp2_qty: float
    stop_order_id: Optional[str] = None
    tp1_order_id: Optional[str] = None
    tp2_order_id: Optional[str] = None
    strategy_tag: str = ""
    status: str = "open"
    tp1_hit: bool = False


@dataclass(slots=True)
class InventorySnapshot:
    symbol: str
    lot: PositionLot | None = None
    protection_ok: bool = False
    last_entry_fill_id: str = ""
    last_exit_fill_id: str = ""


class InventoryLedger:
    def __init__(self) -> None:
        self._by_symbol: dict[str, InventorySnapshot] = {}

    def snapshot(self, symbol: str) -> InventorySnapshot:
        return self._by_symbol.setdefault(symbol, InventorySnapshot(symbol=symbol))

    def sync_from_fill(
        self,
        *,
        fill: Fill,
        position: Position,
        leverage: float,
        stop_price: float,
        tp1_price: float,
        tp2_price: float,
        tp1_qty: float,
        tp2_qty: float,
        strategy_tag: str,
        is_reduce_only: bool,
    ) -> InventorySnapshot:
        snap = self.snapshot(fill.symbol)
        if is_reduce_only or position.size == 0:
            if snap.lot is not None:
                snap.last_exit_fill_id = fill.fill_id or fill.client_order_id
                snap.lot.qty = abs(position.size)
                snap.lot.notional = abs(position.size) * (position.mark_price or position.entry_price)
                if position.size == 0:
                    snap.lot.status = "closed"
                    snap.lot = None
            snap.protection_ok = False
            return snap

        side = Side.BUY if position.size > 0 else Side.SELL
        lot = snap.lot
        if lot is None:
            lot = PositionLot(
                lot_id=fill.fill_id or fill.client_order_id,
                symbol=fill.symbol,
                side=side.value,
                entry_price=position.entry_price,
                initial_qty=abs(position.size),
                qty=abs(position.size),
                notional=abs(position.size) * (position.mark_price or position.entry_price),
                leverage=leverage,
                stop_price=stop_price,
                tp1_price=tp1_price,
                tp2_price=tp2_price,
                tp1_qty=tp1_qty,
                tp2_qty=tp2_qty,
                strategy_tag=strategy_tag,
            )
            snap.lot = lot
        else:
            lot.side = side.value
            lot.entry_price = position.entry_price
            lot.qty = abs(position.size)
            lot.notional = abs(position.size) * (position.mark_price or position.entry_price)
            lot.leverage = leverage
            lot.stop_price = stop_price
            lot.tp1_price = tp1_price
            lot.tp2_price = tp2_price
            lot.tp1_qty = tp1_qty
            lot.tp2_qty = tp2_qty
            lot.status = "open"
        snap.last_entry_fill_id = fill.fill_id or fill.client_order_id
        snap.protection_ok = False
        return snap

    def attach_protection(
        self,
        symbol: str,
        *,
        stop_order_id: str,
        tp1_order_id: str,
        tp2_order_id: str | None,
    ) -> InventorySnapshot:
        snap = self.snapshot(symbol)
        if snap.lot is None:
            raise RuntimeError(f"cannot attach protection without open lot for {symbol}")
        snap.lot.stop_order_id = stop_order_id
        snap.lot.tp1_order_id = tp1_order_id
        snap.lot.tp2_order_id = tp2_order_id
        snap.protection_ok = True
        return snap

    def clear_protection(self, symbol: str) -> InventorySnapshot:
        snap = self.snapshot(symbol)
        if snap.lot is not None:
            snap.lot.stop_order_id = None
            snap.lot.tp1_order_id = None
            snap.lot.tp2_order_id = None
        snap.protection_ok = False
        return snap

    def mark_tp1_hit(self, symbol: str) -> InventorySnapshot:
        snap = self.snapshot(symbol)
        if snap.lot is not None:
            snap.lot.tp1_hit = True
        return snap

    def has_open_lot(self, symbol: str) -> bool:
        snap = self.snapshot(symbol)
        return snap.lot is not None and snap.lot.status == "open" and snap.lot.qty > 0
