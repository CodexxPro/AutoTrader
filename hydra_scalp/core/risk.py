from __future__ import annotations

from dataclasses import dataclass

from hydra_scalp.core.models import Balance, OrderIntent, Position, Side


@dataclass(slots=True)
class RiskConfig:
    max_leverage: float
    max_position_notional_usd: float
    max_margin_per_trade_usd: float
    max_daily_loss_pct: float
    max_trade_risk_pct: float
    max_open_positions: int
    cooldown_seconds: int
    max_spread_bps: float
    min_top_depth: float
    require_isolated_only: bool = True
    allow_entry_market_orders: bool = False


class RiskViolation(Exception):
    pass


class RiskEngine:
    def __init__(self, config: RiskConfig) -> None:
        self.config = config
        self.daily_pnl_pct = 0.0
        self.disconnects = 0
        self.abnormal_fills = 0

    def assert_can_trade(self, live_mode: bool, ack_value: str | None) -> None:
        if live_mode and ack_value != "I_UNDERSTAND_THE_RISK":
            raise RiskViolation("Live mode requires explicit HYDRA_LIVE_ACK acknowledgement.")

    def validate_order(
        self,
        balance: Balance,
        position: Position,
        intent: OrderIntent,
        mark_price: float,
        open_positions: int,
        spread_bps: float = 0.0,
        bid_size: float = 0.0,
        ask_size: float = 0.0,
    ) -> None:
        if self.daily_pnl_pct <= -self.config.max_daily_loss_pct:
            raise RiskViolation("Daily loss limit reached.")

        if open_positions >= self.config.max_open_positions and not position.is_open:
            raise RiskViolation("Too many open positions.")

        if (
            intent.order_type.value == "MARKET"
            and not intent.reduce_only
            and not self.config.allow_entry_market_orders
        ):
            raise RiskViolation("Market entries are disabled.")

        if spread_bps > self.config.max_spread_bps:
            raise RiskViolation("Spread exceeds cap.")

        if bid_size < self.config.min_top_depth or ask_size < self.config.min_top_depth:
            raise RiskViolation("Top-of-book depth below minimum.")

        notional = abs(intent.size * (intent.price or mark_price))
        if notional > self.config.max_position_notional_usd:
            raise RiskViolation("Order exceeds max position notional.")

        margin_required = 0.0 if self.config.max_leverage <= 0 else notional / self.config.max_leverage
        if margin_required > self.config.max_margin_per_trade_usd:
            raise RiskViolation("Order exceeds max margin per trade.")

        implied_leverage = 0.0 if balance.equity_usd <= 0 else notional / balance.equity_usd
        if implied_leverage > self.config.max_leverage:
            raise RiskViolation("Order exceeds leverage cap.")

        if intent.side == Side.BUY and balance.free_collateral_usd <= 0:
            raise RiskViolation("No free collateral available.")

        if position.is_open and position.size * (1 if intent.side == Side.BUY else -1) > 0:
            raise RiskViolation("Directional stacking is disabled.")
