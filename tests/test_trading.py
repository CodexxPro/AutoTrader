from __future__ import annotations

from types import SimpleNamespace

import pytest

from hydra_scalp.adapters.dydx.client import DydxNetworkConfig
from hydra_scalp.adapters.dydx.sdk import DydxCredentials
from hydra_scalp.adapters.dydx.trading import DydxTradingClient, _with_camel_case_keys


def _client() -> DydxTradingClient:
    return DydxTradingClient(
        network=DydxNetworkConfig(
            indexer_rest_url="https://example.invalid/rest",
            indexer_ws_url="wss://example.invalid/ws",
            node_grpc_url="grpc.example.invalid:443",
            symbol="BTC-USD",
            use_testnet=True,
        ),
        credentials=DydxCredentials(),
    )


@pytest.mark.asyncio
async def test_market_cache_is_warmed_from_rest_once_at_startup() -> None:
    client = _client()
    captured: list[dict] = []

    class _FakeMarket:
        def __init__(self, payload: dict) -> None:
            captured.append(payload)

    async def _get_market(symbol: str) -> dict:
        return {"ticker": symbol, "clobPairId": "1"}

    client._sdk = SimpleNamespace(node_market_mod=SimpleNamespace(Market=_FakeMarket))  # type: ignore[assignment]
    client._rest = SimpleNamespace(get_market=_get_market)  # type: ignore[assignment]

    await client.warm_market_cache(["BTC-USD"])

    assert captured[0]["ticker"] == "BTC-USD"


@pytest.mark.asyncio
async def test_market_cache_falls_back_to_node_metadata_when_rest_fails() -> None:
    client = _client()
    captured: list[dict] = []

    class _FakeMarket:
        def __init__(self, payload: dict) -> None:
            captured.append(payload)

    async def _get_market(symbol: str) -> dict:
        raise RuntimeError("rest unavailable")

    async def _get_perpetuals() -> object:
        return SimpleNamespace(
            perpetual=[
                SimpleNamespace(
                    params=SimpleNamespace(
                        id=1,
                        ticker="BTC-USD",
                        atomic_resolution=-10,
                    )
                )
            ]
        )

    async def _get_clob_pairs() -> object:
        return SimpleNamespace(
            clob_pair=[
                SimpleNamespace(
                    id=42,
                    step_base_quantums=1000,
                    subticks_per_tick=100000,
                    quantum_conversion_exponent=-9,
                    perpetual_clob_metadata=SimpleNamespace(perpetual_id=1),
                    HasField=lambda name: name == "perpetual_clob_metadata",
                )
            ]
        )

    async def _node_client(_network: object) -> object:
        return SimpleNamespace(
            get_perpetuals=_get_perpetuals,
            get_clob_pairs=_get_clob_pairs,
        )

    client._sdk = SimpleNamespace(
        node_market_mod=SimpleNamespace(Market=_FakeMarket),
        make_network=lambda **kwargs: object(),
    )  # type: ignore[assignment]
    client._rest = SimpleNamespace(get_market=_get_market)  # type: ignore[assignment]
    client._node_client = _node_client  # type: ignore[method-assign]

    await client.warm_market_cache(["BTC-USD"])

    assert captured[0]["ticker"] == "BTC-USD"
    assert captured[0]["clobPairId"] == 42
    assert captured[0]["stepBaseQuantums"] == 1000


@pytest.mark.asyncio
async def test_market_metadata_uses_primed_cache_before_network_lookup() -> None:
    client = _client()
    captured: list[dict] = []

    class _FakeMarket:
        def __init__(self, payload: dict) -> None:
            captured.append(payload)

    client._sdk = SimpleNamespace(node_market_mod=SimpleNamespace(Market=_FakeMarket))  # type: ignore[assignment]
    client.prime_market("BTC-USD", {"ticker": "BTC-USD", "clobPairId": "1"})

    market = await client._market(indexer=SimpleNamespace(), symbol="BTC-USD")

    assert market is not None
    assert captured[0]["ticker"] == "BTC-USD"


@pytest.mark.asyncio
async def test_market_metadata_requires_startup_priming() -> None:
    client = _client()

    with pytest.raises(RuntimeError, match="market metadata not primed"):
        await client._market(indexer=SimpleNamespace(), symbol="BTC-USD")


def test_market_metadata_normalizer_adds_camel_case_aliases() -> None:
    payload = _with_camel_case_keys(
        {
            "ticker": "BTC-USD",
            "clob_pair_id": "1",
            "atomic_resolution": -10,
            "nested_value": {"step_base_quantums": "1000"},
        }
    )

    assert payload["clobPairId"] == "1"
    assert payload["atomicResolution"] == -10
    assert payload["nestedValue"]["stepBaseQuantums"] == "1000"
