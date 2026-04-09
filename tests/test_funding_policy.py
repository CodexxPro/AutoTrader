from datetime import datetime, timedelta, timezone

from hydra_scalp.core.funding import FundingAwareExecutionPolicy, FundingPolicyConfig
from hydra_scalp.core.models import FundingSnapshot, OrderIntent, OrderType, Side


def test_funding_policy_blocks_costly_long_close_to_settlement() -> None:
    policy = FundingAwareExecutionPolicy(
        FundingPolicyConfig(
            max_abs_funding_rate_bps=10.0,
            avoid_before_funding_seconds=300,
            avoid_after_funding_seconds=45,
            settlement_interval_seconds=3600,
            min_edge_over_funding_bps=1.0,
            allow_missing_funding_snapshot=False,
        )
    )
    now = datetime.now(timezone.utc)
    policy.update(
        FundingSnapshot(
            symbol="BTC-USD",
            next_funding_rate=0.0008,
            next_funding_at=now + timedelta(seconds=120),
        )
    )
    decision = policy.evaluate_entry(
        intent=OrderIntent(
            symbol="BTC-USD",
            side=Side.BUY,
            order_type=OrderType.LIMIT,
            size=1.0,
            price=100.0,
        ),
        expected_edge_bps=20.0,
        now=now,
    )
    assert decision.allowed is False
    assert decision.reason == "funding_window_before_settlement"


def test_funding_policy_allows_short_when_longs_pay() -> None:
    policy = FundingAwareExecutionPolicy(FundingPolicyConfig())
    now = datetime.now(timezone.utc)
    policy.update(
        FundingSnapshot(
            symbol="BTC-USD",
            next_funding_rate=0.0008,
            next_funding_at=now + timedelta(hours=1),
        )
    )
    decision = policy.evaluate_entry(
        intent=OrderIntent(
            symbol="BTC-USD",
            side=Side.SELL,
            order_type=OrderType.LIMIT,
            size=1.0,
            price=100.0,
        ),
        expected_edge_bps=2.0,
        now=now,
    )
    assert decision.allowed is True
