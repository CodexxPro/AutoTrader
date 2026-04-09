import asyncio

from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.models import Balance, Fill, Position, Side
from hydra_scalp.core.portfolio import Portfolio
from hydra_scalp.core.reconciliation import ReconciliationConfig, ReconciliationService, RemoteState


class _DummyRest:
    pass


class _DummyAccount:
    def __init__(self) -> None:
        self.credentials = type("Creds", (), {"address": "", "subaccount_number": 0})()
        self.rest = _DummyRest()


def test_reconciliation_detects_balance_and_position_drift() -> None:
    portfolio = Portfolio()
    portfolio.apply_balance(Balance(equity_usd=100.0, free_collateral_usd=90.0))
    portfolio.apply_position(Position(symbol="BTC-USD", size=1.0, entry_price=100.0))

    service = ReconciliationService(
        account=_DummyAccount(),
        portfolio=portfolio,
        bus=EventBus(),
        config=ReconciliationConfig(),
        symbol="BTC-USD",
    )
    drift = service.compare(
        RemoteState(
            balance=Balance(equity_usd=120.0, free_collateral_usd=110.0),
            positions={"BTC-USD": Position(symbol="BTC-USD", size=0.5, entry_price=101.0)},
        )
    )
    assert "balance" in drift
    assert "positions" in drift


def test_reconciliation_apply_remote_state_applies_new_fill_once() -> None:
    portfolio = Portfolio()
    service = ReconciliationService(
        account=_DummyAccount(),
        portfolio=portfolio,
        bus=EventBus(),
        config=ReconciliationConfig(),
        symbol="BTC-USD",
    )
    remote = RemoteState(
        balance=Balance(equity_usd=1000.0, free_collateral_usd=999.0),
        positions={"BTC-USD": Position(symbol="BTC-USD", size=0.1, entry_price=100.0)},
        fills=[
            Fill(
                symbol="BTC-USD",
                side=Side.BUY,
                size=0.1,
                price=100.0,
                fee_usd=1.0,
                client_order_id="abc",
                fill_id="fill-1",
            )
        ],
    )
    service.apply_remote_state(remote, source="test")
    assert portfolio.positions["BTC-USD"].size == 0.1


async def test_reconciliation_run_tolerates_bootstrap_failure() -> None:
    portfolio = Portfolio()
    service = ReconciliationService(
        account=_DummyAccount(),
        portfolio=portfolio,
        bus=EventBus(),
        config=ReconciliationConfig(interval_seconds=0.01),
        symbol="BTC-USD",
    )
    service.account.credentials.address = "configured"

    calls = {"count": 0}

    async def fake_fetch_remote_state() -> RemoteState:
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("bootstrap failed")
        if calls["count"] == 2:
            return RemoteState(balance=Balance(equity_usd=100.0, free_collateral_usd=100.0))
        raise asyncio.CancelledError()

    service.fetch_remote_state = fake_fetch_remote_state  # type: ignore[method-assign]

    try:
        await service.run()
    except asyncio.CancelledError:
        pass

    assert calls["count"] >= 2
