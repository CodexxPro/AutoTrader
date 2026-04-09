from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_exponential

from hydra_scalp.adapters.dydx.sdk import DydxSdk


@dataclass(slots=True)
class DydxNetworkConfig:
    indexer_rest_url: str
    indexer_ws_url: str
    node_grpc_url: str | None
    symbol: str
    use_testnet: bool = True


class DydxRestClient:
    def __init__(self, config: DydxNetworkConfig) -> None:
        self.config = config
        self._sdk = DydxSdk()
        self._network: Any | None = None
        self._indexer: Any | None = None
        self._http = httpx.AsyncClient(base_url=config.indexer_rest_url, timeout=10.0)

    async def _sdk_indexer(self) -> Any:
        if self._indexer is None:
            self._network = self._sdk.make_network(
                use_testnet=self.config.use_testnet,
                rest_indexer=self.config.indexer_rest_url,
                websocket_indexer=self.config.indexer_ws_url,
                node_url=self.config.node_grpc_url,
            )
            self._indexer = self._sdk.make_indexer_client(self._network)
        return self._indexer

    async def _call_with_retry(self, fn: Any) -> dict:
        async for attempt in AsyncRetrying(
            retry=retry_if_exception(_is_retryable_indexer_error),
            wait=wait_exponential(multiplier=0.5, min=0.5, max=8.0),
            stop=stop_after_attempt(4),
            reraise=True,
        ):
            with attempt:
                return await fn()
        raise RuntimeError("unreachable")

    async def get_markets(self, market: str | None = None) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(lambda: indexer.markets.get_perpetual_markets(market))

    async def get_market(self, market: str) -> dict:
        payload = await self.get_markets(market)
        return payload["markets"][market]

    async def get_orderbook(self, market: str) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(
            lambda: indexer.markets.get_perpetual_market_orderbook(market=market)
        )

    async def get_trades(self, market: str) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(lambda: indexer.markets.get_perpetual_market_trades(market=market))

    async def get_perpetual_market_historical_funding(
        self,
        market: str,
        *,
        effective_before_or_at: str | None = None,
        effective_before_or_at_height: int | None = None,
        limit: int | None = None,
    ) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(
            lambda: indexer.markets.get_perpetual_market_historical_funding(
                market=market,
                effective_before_or_at=effective_before_or_at,
                effective_before_or_at_height=effective_before_or_at_height,
                limit=limit,
            )
        )

    async def get_time(self) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(indexer.utility.get_time)

    async def get_height(self) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(indexer.utility.get_height)

    async def get_subaccount(self, address: str, subaccount_number: int) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(lambda: indexer.account.get_subaccount(address, subaccount_number))

    async def get_subaccount_orders(
        self,
        address: str,
        subaccount_number: int,
        *,
        ticker: str | None = None,
        status: str | None = None,
        return_latest_orders: bool | None = None,
    ) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(
            lambda: indexer.account.get_subaccount_orders(
                address,
                subaccount_number,
                ticker=ticker,
                status=status,
                return_latest_orders=return_latest_orders,
            )
        )

    async def get_subaccount_perpetual_positions(
        self,
        address: str,
        subaccount_number: int,
        *,
        status: str | None = None,
        limit: int | None = None,
        created_before_or_at_height: int | None = None,
        created_before_or_at: str | None = None,
    ) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(
            lambda: indexer.account.get_subaccount_perpetual_positions(
                address,
                subaccount_number,
                status=status,
                limit=limit,
                created_before_or_at_height=created_before_or_at_height,
                created_before_or_at=created_before_or_at,
            )
        )

    async def get_subaccount_fills(
        self,
        address: str,
        subaccount_number: int,
        *,
        ticker: str | None = None,
        limit: int | None = None,
        created_before_or_at_height: int | None = None,
        created_before_or_at: str | None = None,
    ) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(
            lambda: indexer.account.get_subaccount_fills(
                address,
                subaccount_number,
                ticker=ticker,
                limit=limit,
                created_before_or_at_height=created_before_or_at_height,
                created_before_or_at=created_before_or_at,
            )
        )

    async def get_funding_payments(
        self,
        address: str,
        subaccount_number: int,
        *,
        ticker: str | None = None,
        limit: int | None = None,
        after_or_at: str | None = None,
    ) -> dict:
        indexer = await self._sdk_indexer()
        return await self._call_with_retry(
            lambda: indexer.account.get_funding_payments(
                address,
                subaccount_number,
                ticker=ticker,
                limit=limit,
                after_or_at=after_or_at,
            )
        )

    async def close(self) -> None:
        await self._http.aclose()


def _is_retryable_indexer_error(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500
    return False
