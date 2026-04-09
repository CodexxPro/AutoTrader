from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

from hydra_scalp.adapters.base import TradingAdapter
from hydra_scalp.adapters.dydx.client import DydxNetworkConfig, DydxRestClient
from hydra_scalp.adapters.dydx.sdk import DydxCredentials, DydxSdk
from hydra_scalp.core.models import OrderIntent, Side
from hydra_scalp.infra.logging import get_logger


@dataclass(slots=True)
class SubmittedOrder:
    client_order_id: str
    numeric_client_id: int
    symbol: str
    order_id: Any
    order_flags: int
    good_til_block: int | None = None
    good_til_block_time: Any | None = None


class DydxTradingClient(TradingAdapter):
    def __init__(
        self,
        network: DydxNetworkConfig,
        credentials: DydxCredentials,
        live_mode: bool = False,
    ) -> None:
        self.network = network
        self.credentials = credentials
        self.live_mode = live_mode
        self.log = get_logger(__name__)
        self._sdk = DydxSdk()
        self._rest = DydxRestClient(network)
        self._node: Any | None = None
        self._indexer: Any | None = None
        self._market_cache: dict[str, Any] = {}
        self._submitted: dict[str, SubmittedOrder] = {}

    def prime_market(self, symbol: str, market_payload: dict[str, Any]) -> None:
        if symbol in self._market_cache or not isinstance(market_payload, dict):
            return
        try:
            self._market_cache[symbol] = self._sdk.node_market_mod.Market(
                _with_camel_case_keys(market_payload)
            )
            self.log.info("market_metadata_primed", symbol=symbol)
        except Exception as exc:
            self.log.warning("market_metadata_prime_failed", symbol=symbol, error=str(exc))

    def has_market(self, symbol: str) -> bool:
        return symbol in self._market_cache

    async def warm_market_cache(self, symbols: list[str]) -> None:
        missing = [symbol for symbol in symbols if symbol not in self._market_cache]
        if not missing:
            return
        try:
            for symbol in missing:
                market = await self._rest.get_market(symbol)
                self.prime_market(symbol, market)
            return
        except Exception as exc:
            self.log.warning("market_metadata_rest_warm_failed", symbols=missing, error=str(exc))
        await self._warm_market_cache_from_node(missing)

    async def place_order(self, intent: OrderIntent) -> dict:
        self.log.info(
            "place_order_requested",
            live_mode=self.live_mode,
            symbol=intent.symbol,
            client_order_id=intent.client_order_id,
            side=intent.side.value,
            size=intent.size,
            price=intent.price,
        )
        if not self.credentials.is_configured:
            self.log.info(
                "place_order_dry_run",
                reason="missing_credentials",
                client_order_id=intent.client_order_id,
                symbol=intent.symbol,
            )
            return {
                "status": "dry_run_missing_credentials",
                "client_order_id": intent.client_order_id,
                "symbol": intent.symbol,
            }

        if not self.live_mode:
            self.log.info(
                "place_order_paper_mode",
                client_order_id=intent.client_order_id,
                symbol=intent.symbol,
            )
            return {
                "status": "paper_mode_no_send",
                "client_order_id": intent.client_order_id,
                "symbol": intent.symbol,
            }

        sdk = self._sdk
        network = sdk.make_network(
            use_testnet=self.network.use_testnet,
            rest_indexer=self.network.indexer_rest_url,
            websocket_indexer=self.network.indexer_ws_url,
            node_url=self.network.node_grpc_url,
        )
        node = await self._node_client(network)
        indexer = await self._indexer_client(network)
        market_builder = await self._market(indexer=indexer, symbol=intent.symbol)

        package = sdk.package
        rest_constants = sdk.rest_constants_mod
        order_pb2 = sdk.order_pb2

        order_flag_name = (
            "SHORT_TERM"
            if self.credentials.order_mode.lower() == "short_term"
            else "LONG_TERM"
        )
        order_flags = int(getattr(package.OrderFlags, order_flag_name))
        numeric_client_id = self._numeric_client_id(intent.client_order_id, int(package.MAX_CLIENT_ID))
        order_id = market_builder.order_id(
            self.credentials.address,
            self.credentials.subaccount_number,
            numeric_client_id,
            order_flags,
        )

        side = (
            order_pb2.Order.Side.SIDE_BUY
            if intent.side == Side.BUY
            else order_pb2.Order.Side.SIDE_SELL
        )
        order_type = (
            rest_constants.OrderType.MARKET
            if intent.order_type.value == "MARKET"
            else rest_constants.OrderType.LIMIT
        )
        tif = order_pb2.Order.TimeInForce.TIME_IN_FORCE_UNSPECIFIED
        post_only = bool(intent.post_only)
        if intent.reduce_only:
            tif = order_pb2.Order.TimeInForce.TIME_IN_FORCE_IOC
            post_only = False
        elif intent.post_only:
            tif = order_pb2.Order.TimeInForce.TIME_IN_FORCE_POST_ONLY

        current_block = await node.latest_block_height()
        order_kwargs: dict[str, Any] = {
            "order_id": order_id,
            "order_type": order_type,
            "side": side,
            "size": intent.size,
            "price": 0 if intent.price is None else intent.price,
            "time_in_force": tif,
            "reduce_only": intent.reduce_only,
            "post_only": post_only,
        }

        good_til_block: int | None = None
        good_til_block_time: Any | None = None
        if order_flag_name == "SHORT_TERM":
            good_til_block = current_block + self.credentials.short_term_good_til_blocks
            order_kwargs["good_til_block"] = good_til_block
        else:
            since_now = sdk.node_market_mod.since_now
            good_til_block_time = since_now(seconds=self.credentials.stateful_good_til_seconds)
            order_kwargs["good_til_block_time"] = good_til_block_time

        order = market_builder.order(**order_kwargs)
        wallet = await sdk.make_wallet(node, self.credentials)
        transaction = await node.place_order(wallet=wallet, order=order)
        tx_text = str(transaction)
        tx_error = _extract_tx_error(tx_text)
        if tx_error is not None:
            raise RuntimeError(tx_error)

        self._submitted[intent.client_order_id] = SubmittedOrder(
            client_order_id=intent.client_order_id,
            numeric_client_id=numeric_client_id,
            symbol=intent.symbol,
            order_id=order_id,
            order_flags=order_flags,
            good_til_block=good_til_block,
            good_til_block_time=good_til_block_time,
        )
        self.log.info(
            "place_order_sent",
            client_order_id=intent.client_order_id,
            numeric_client_id=numeric_client_id,
            symbol=intent.symbol,
            order_mode=self.credentials.order_mode,
            live_mode=self.live_mode,
        )
        return {
            "status": "submitted",
            "client_order_id": intent.client_order_id,
            "numeric_client_id": numeric_client_id,
            "symbol": intent.symbol,
            "tx": tx_text,
        }

    async def cancel_order(self, client_order_id: str, symbol: str) -> dict:
        if not self.live_mode:
            self.log.info("cancel_order_paper_mode", client_order_id=client_order_id, symbol=symbol)
            return {
                "status": "paper_mode_no_send",
                "client_order_id": client_order_id,
                "symbol": symbol,
            }

        submitted = self._submitted.get(client_order_id)
        if submitted is None:
            self.log.warning(
                "cancel_order_unknown",
                client_order_id=client_order_id,
                symbol=symbol,
            )
            return {
                "status": "unknown_client_order_id",
                "client_order_id": client_order_id,
                "symbol": symbol,
            }

        network = self._sdk.make_network(
            use_testnet=self.network.use_testnet,
            rest_indexer=self.network.indexer_rest_url,
            websocket_indexer=self.network.indexer_ws_url,
            node_url=self.network.node_grpc_url,
        )
        node = await self._node_client(network)
        wallet = await self._sdk.make_wallet(node, self.credentials)
        if submitted.good_til_block is not None:
            current_block = await node.latest_block_height()
            cancel_response = await node.cancel_order(
                wallet,
                submitted.order_id,
                good_til_block=max(
                    current_block + self.credentials.short_term_good_til_blocks,
                    submitted.good_til_block + 1,
                ),
            )
        else:
            since_now = self._sdk.node_market_mod.since_now
            cancel_response = await node.cancel_order(
                wallet,
                submitted.order_id,
                good_til_block_time=since_now(seconds=self.credentials.stateful_good_til_seconds),
            )
        self.log.info("cancel_order_sent", client_order_id=client_order_id, symbol=symbol)
        return {
            "status": "cancel_submitted",
            "client_order_id": client_order_id,
            "symbol": symbol,
            "tx": str(cancel_response),
        }

    async def _node_client(self, network: Any) -> Any:
        if self._node is None:
            self._node = await self._sdk.make_node_client(network)
        return self._node

    async def _indexer_client(self, network: Any) -> Any:
        if self._indexer is None:
            self._indexer = self._sdk.make_indexer_client(network)
        return self._indexer

    async def _market(self, *, indexer: Any, symbol: str) -> Any:
        if symbol not in self._market_cache:
            raise RuntimeError(f"market metadata not primed for {symbol}")
        return self._market_cache[symbol]

    async def _warm_market_cache_from_node(self, symbols: list[str]) -> None:
        network = self._sdk.make_network(
            use_testnet=self.network.use_testnet,
            rest_indexer=self.network.indexer_rest_url,
            websocket_indexer=self.network.indexer_ws_url,
            node_url=self.network.node_grpc_url,
        )
        node = await self._node_client(network)
        perpetuals_response = await node.get_perpetuals()
        clob_pairs_response = await node.get_clob_pairs()

        perpetuals_by_ticker: dict[str, Any] = {}
        perpetuals_by_id: dict[int, Any] = {}
        for perpetual in perpetuals_response.perpetual:
            params = perpetual.params
            perpetuals_by_ticker[params.ticker] = params
            perpetuals_by_id[int(params.id)] = params

        for clob_pair in clob_pairs_response.clob_pair:
            if not clob_pair.HasField("perpetual_clob_metadata"):
                continue
            perpetual_id = int(clob_pair.perpetual_clob_metadata.perpetual_id)
            params = perpetuals_by_id.get(perpetual_id)
            if params is None or params.ticker not in symbols:
                continue
            self.prime_market(
                params.ticker,
                {
                    "ticker": params.ticker,
                    "clob_pair_id": int(clob_pair.id),
                    "atomic_resolution": int(params.atomic_resolution),
                    "step_base_quantums": int(clob_pair.step_base_quantums),
                    "subticks_per_tick": int(clob_pair.subticks_per_tick),
                    "quantum_conversion_exponent": int(clob_pair.quantum_conversion_exponent),
                },
            )

    @staticmethod
    def _numeric_client_id(client_order_id: str, max_client_id: int) -> int:
        if client_order_id.isdigit():
            return int(client_order_id) % max_client_id
        digest = hashlib.blake2b(client_order_id.encode("utf-8"), digest_size=8).digest()
        return int.from_bytes(digest, "big") % max_client_id


def _extract_tx_error(tx_text: str) -> str | None:
    match = re.search(r"\bcode:\s*(\d+)", tx_text)
    if match is None:
        return None
    code = int(match.group(1))
    if code == 0:
        return None
    raw_log_match = re.search(r'raw_log:\s*"([^"]*)"', tx_text)
    raw_log = raw_log_match.group(1) if raw_log_match else tx_text
    codespace_match = re.search(r'codespace:\s*"([^"]*)"', tx_text)
    codespace = codespace_match.group(1) if codespace_match else "unknown"
    return f"{codespace}:{code}:{raw_log}"


def _with_camel_case_keys(value: Any) -> Any:
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            normalized[key] = _with_camel_case_keys(item)
            if isinstance(key, str) and "_" in key:
                normalized[_snake_to_camel(key)] = normalized[key]
        return normalized
    if isinstance(value, list):
        return [_with_camel_case_keys(item) for item in value]
    return value


def _snake_to_camel(value: str) -> str:
    head, *tail = value.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in tail)
