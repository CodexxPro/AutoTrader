from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class SessionGuardConfig:
    max_consecutive_losses: int
    max_order_failures: int
    max_data_staleness_ms: int
    max_protection_failures: int


@dataclass(slots=True)
class SessionStats:
    consecutive_losses: int = 0
    order_failures: int = 0
    protection_failures: int = 0
    data_staleness_ms: int = 0


class SessionGuard:
    def __init__(self, config: SessionGuardConfig) -> None:
        self.config = config
        self.stats = SessionStats()

    def record_order_failure(self) -> None:
        self.stats.order_failures += 1

    def record_protection_failure(self) -> None:
        self.stats.protection_failures += 1

    def update_staleness(self, staleness_ms: int) -> None:
        self.stats.data_staleness_ms = staleness_ms

    def record_trade_outcome(self, realized_pnl_usd: float) -> None:
        if realized_pnl_usd < 0:
            self.stats.consecutive_losses += 1
        elif realized_pnl_usd > 0:
            self.stats.consecutive_losses = 0

    def should_halt(self) -> bool:
        return (
            self.stats.consecutive_losses >= self.config.max_consecutive_losses
            or self.stats.order_failures >= self.config.max_order_failures
            or self.stats.protection_failures >= self.config.max_protection_failures
            or self.stats.data_staleness_ms > self.config.max_data_staleness_ms
        )
