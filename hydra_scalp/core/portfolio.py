from __future__ import annotations

from hydra_scalp.core.models import Balance, Fill, OrderState, OrderStatus, Position, Side, utcnow


class Portfolio:
    def __init__(
        self,
        *,
        initial_equity_usd: float = 1000.0,
        initial_free_collateral_usd: float | None = None,
    ) -> None:
        self.positions: dict[str, Position] = {}
        self.orders: dict[str, OrderState] = {}
        free_collateral = initial_equity_usd if initial_free_collateral_usd is None else initial_free_collateral_usd
        self.balance = Balance(
            equity_usd=initial_equity_usd,
            free_collateral_usd=free_collateral,
            quote_balance_usd=initial_equity_usd,
        )
        self.realized_pnl_usd = 0.0

    def apply_fill(self, fill: Fill) -> Position:
        pos = self.positions.get(fill.symbol, Position(symbol=fill.symbol))
        signed_fill = fill.size if fill.side == Side.BUY else -fill.size
        realized = 0.0

        if not pos.is_open:
            pos.size = signed_fill
            pos.entry_price = fill.price
        elif pos.size * signed_fill > 0:
            new_abs = abs(pos.size) + abs(signed_fill)
            if new_abs > 0:
                pos.entry_price = ((abs(pos.size) * pos.entry_price) + (abs(signed_fill) * fill.price)) / new_abs
            pos.size += signed_fill
        else:
            closing = min(abs(pos.size), abs(signed_fill))
            pnl_per_unit = (fill.price - pos.entry_price) if pos.size > 0 else (pos.entry_price - fill.price)
            realized = closing * pnl_per_unit
            pos.realized_pnl_usd += realized
            self.realized_pnl_usd += realized
            remainder = pos.size + signed_fill
            if remainder == 0:
                pos.size = 0.0
                pos.entry_price = 0.0
            elif pos.size * remainder > 0:
                pos.size = remainder
            else:
                pos.size = remainder
                pos.entry_price = fill.price
        pos.mark_price = fill.price
        pos.updated_at = fill.ts
        self.positions[fill.symbol] = pos

        self.balance.free_collateral_usd = max(self.balance.free_collateral_usd - fill.fee_usd, 0.0)
        self.balance.equity_usd += realized
        self.balance.ts = fill.ts

        if fill.client_order_id:
            state = self.orders.get(fill.client_order_id)
            if state is not None:
                state.filled_size += fill.size
                state.updated_at = fill.ts
                if state.filled_size >= state.size:
                    state.status = OrderStatus.FILLED
                else:
                    state.status = OrderStatus.PARTIALLY_FILLED
        return pos

    def apply_position(self, position: Position) -> Position:
        position.updated_at = position.updated_at or utcnow()
        self.positions[position.symbol] = position
        return position

    def apply_balance(self, balance: Balance) -> None:
        self.balance = balance

    def apply_order_state(self, state: OrderState) -> OrderState:
        current = self.orders.get(state.client_order_id)
        if current and current.updated_at > state.updated_at:
            return current
        self.orders[state.client_order_id] = state
        return state
