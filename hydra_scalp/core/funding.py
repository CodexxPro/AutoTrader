from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from hydra_scalp.core.models import FundingSnapshot, OrderIntent, Position, Side


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class FundingPolicyConfig:
    max_abs_funding_rate_bps: float = 8.0
    avoid_before_funding_seconds: int = 300
    avoid_after_funding_seconds: int = 45
    settlement_interval_seconds: int = 3600
    min_edge_over_funding_bps: float = 1.0
    allow_missing_funding_snapshot: bool = True


@dataclass(slots=True)
class FundingDecision:
    allowed: bool
    reason: str
    required_edge_bps: float
    funding_cost_bps: float


class FundingAwareExecutionPolicy:
    def __init__(self, config: FundingPolicyConfig) -> None:
        self.config = config
        self._funding: dict[str, FundingSnapshot] = {}
        self._last_settlement_seen: dict[str, datetime] = {}

    def update(self, snapshot: FundingSnapshot) -> None:
        self._funding[snapshot.symbol] = snapshot
        if snapshot.effective_at is not None:
            self._last_settlement_seen[snapshot.symbol] = snapshot.effective_at

    def snapshot(self, symbol: str) -> FundingSnapshot | None:
        return self._funding.get(symbol)

    def evaluate_entry(
        self,
        *,
        intent: OrderIntent,
        expected_edge_bps: float,
        position: Position | None = None,
        now: datetime | None = None,
    ) -> FundingDecision:
        now = now or utcnow()
        if intent.reduce_only:
            return FundingDecision(True, "reduce_only", 0.0, 0.0)

        snap = self._funding.get(intent.symbol)
        if snap is None:
            return FundingDecision(
                self.config.allow_missing_funding_snapshot,
                "missing_funding_snapshot",
                0.0,
                0.0,
            )

        next_at = snap.next_funding_at or self._infer_next_funding_at(intent.symbol, snap, now)
        funding_cost_bps = snap.abs_bps if self._side_pays_funding(intent.side, snap.next_funding_rate) else 0.0
        required_edge = funding_cost_bps + self.config.min_edge_over_funding_bps

        if funding_cost_bps > self.config.max_abs_funding_rate_bps:
            return FundingDecision(False, "funding_rate_too_high", required_edge, funding_cost_bps)

        if next_at is not None:
            if now <= next_at <= now + timedelta(seconds=self.config.avoid_before_funding_seconds) and funding_cost_bps > 0:
                return FundingDecision(False, "funding_window_before_settlement", required_edge, funding_cost_bps)
            if now - timedelta(seconds=self.config.avoid_after_funding_seconds) <= next_at <= now:
                return FundingDecision(False, "funding_window_after_settlement", required_edge, funding_cost_bps)

        if funding_cost_bps > 0 and expected_edge_bps < required_edge:
            return FundingDecision(False, "edge_below_funding_cost", required_edge, funding_cost_bps)

        if position and position.is_open and position.size != 0:
            if position.size > 0 and intent.side == Side.BUY:
                return FundingDecision(True, "existing_long_position", required_edge, funding_cost_bps)
            if position.size < 0 and intent.side == Side.SELL:
                return FundingDecision(True, "existing_short_position", required_edge, funding_cost_bps)

        return FundingDecision(True, "ok", required_edge, funding_cost_bps)

    def _infer_next_funding_at(self, symbol: str, snap: FundingSnapshot, now: datetime) -> datetime | None:
        last = self._last_settlement_seen.get(symbol) or snap.effective_at
        if last is not None:
            candidate = last + timedelta(seconds=self.config.settlement_interval_seconds)
            if candidate < now:
                steps = int((now - candidate).total_seconds() // self.config.settlement_interval_seconds) + 1
                candidate += timedelta(seconds=steps * self.config.settlement_interval_seconds)
            return candidate
        return None

    @staticmethod
    def _side_pays_funding(side: Side, funding_rate: float) -> bool:
        return (side == Side.BUY and funding_rate > 0) or (side == Side.SELL and funding_rate < 0)
