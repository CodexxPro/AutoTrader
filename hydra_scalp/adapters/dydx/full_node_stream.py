from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

import websockets

from hydra_scalp.adapters.dydx.client import DydxNetworkConfig, DydxRestClient
from hydra_scalp.adapters.dydx.parsing import (
    build_fullnode_top_of_book,
    quantums_to_size,
    subticks_to_price,
)
from hydra_scalp.adapters.dydx.sdk import DydxCredentials, DydxSdk, DydxSdkUnavailable
from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.events import Event, EventType
from hydra_scalp.infra.logging import get_logger


@dataclass(slots=True)
class FullNodeMarketInfo:
    symbol: str
    clob_pair_id: int
    atomic_resolution: int
    quantum_conversion_exponent: int


@dataclass(slots=True)
class _BookOrder:
    clob_pair_id: int
    oid: str
    side: str
    subticks: int
    original_quantums: int
    remaining_quantums: int


class _FullNodeOrderBookCache:
    def __init__(self) -> None:
        self.orders: dict[int, dict[str, _BookOrder]] = {}

    def apply_order_place(self, update: dict[str, Any]) -> int | None:
        order = update.get("order") or {}
        oid_dict = order.get("order_id") or {}
        clob_pair_id = _as_int(oid_dict.get("clob_pair_id"))
        if clob_pair_id is None:
            return None
        oid = _order_id_string(oid_dict)
        side = str(order.get("side") or "")
        quantums = _as_int(order.get("quantums")) or 0
        self.orders.setdefault(clob_pair_id, {})[oid] = _BookOrder(
            clob_pair_id=clob_pair_id,
            oid=oid,
            side=side,
            subticks=_as_int(order.get("subticks")) or 0,
            original_quantums=quantums,
            remaining_quantums=quantums,
        )
        return clob_pair_id

    def apply_order_update(self, update: dict[str, Any]) -> int | None:
        oid_dict = update.get("order_id") or {}
        clob_pair_id = _as_int(oid_dict.get("clob_pair_id"))
        if clob_pair_id is None:
            return None
        oid = _order_id_string(oid_dict)
        book = self.orders.setdefault(clob_pair_id, {})
        current = book.get(oid)
        if current is None:
            return clob_pair_id
        total_filled = _as_int(update.get("total_filled_quantums")) or 0
        current.remaining_quantums = max(current.original_quantums - total_filled, 0)
        return clob_pair_id

    def apply_order_remove(self, update: dict[str, Any]) -> int | None:
        oid_dict = update.get("removed_order_id") or {}
        clob_pair_id = _as_int(oid_dict.get("clob_pair_id"))
        if clob_pair_id is None:
            return None
        oid = _order_id_string(oid_dict)
        self.orders.setdefault(clob_pair_id, {}).pop(oid, None)
        return clob_pair_id

    def best_quotes(self, clob_pair_id: int) -> tuple[int | None, int | None, int | None, int | None]:
        orders = self.orders.get(clob_pair_id, {}).values()
        bids = [order for order in orders if "BUY" in order.side and order.remaining_quantums > 0]
        asks = [order for order in orders if "SELL" in order.side and order.remaining_quantums > 0]
        best_bid = max(bids, key=lambda item: item.subticks, default=None)
        best_ask = min(asks, key=lambda item: item.subticks, default=None)
        return (
            best_bid.subticks if best_bid else None,
            best_ask.subticks if best_ask else None,
            best_bid.remaining_quantums if best_bid else None,
            best_ask.remaining_quantums if best_ask else None,
        )


class DydxFullNodeStream:
    def __init__(
        self,
        *,
        network: DydxNetworkConfig,
        credentials: DydxCredentials,
        bus: EventBus,
        symbols: list[str],
        enabled: bool = False,
        transport: str = "grpc",
        websocket_url: str | None = None,
    ) -> None:
        self.network = network
        self.credentials = credentials
        self.bus = bus
        self.symbols = symbols
        self.enabled = enabled
        self.transport = transport.lower()
        self.websocket_url = websocket_url
        self.log = get_logger(__name__)
        self._sdk = DydxSdk()
        self._rest = DydxRestClient(network)
        self._market_by_symbol: dict[str, FullNodeMarketInfo] = {}
        self._market_by_clob_pair: dict[int, FullNodeMarketInfo] = {}
        self._books = _FullNodeOrderBookCache()

    async def run(self) -> None:
        if not self.enabled:
            self.log.info("full_node_stream_disabled")
            while True:
                await asyncio.sleep(3600)
        await self._hydrate_markets()
        while True:
            try:
                if self.transport == "websocket":
                    await self._run_websocket()
                else:
                    await self._run_grpc()
            except DydxSdkUnavailable:
                self.log.warning("full_node_stream_sdk_unavailable")
                while True:
                    await asyncio.sleep(3600)
            except Exception as exc:  # pragma: no cover - network path
                self.log.warning("full_node_stream_reconnect", transport=self.transport, error=str(exc))
                await asyncio.sleep(3)

    async def _hydrate_markets(self) -> None:
        payload = await self._rest.get_markets()
        markets = payload.get("markets") or {}
        for symbol, data in markets.items():
            if self.symbols and symbol not in self.symbols:
                continue
            clob_pair_id = _as_int(data.get("clobPairId") or data.get("clob_pair_id"))
            if clob_pair_id is None:
                continue
            info = FullNodeMarketInfo(
                symbol=symbol,
                clob_pair_id=clob_pair_id,
                atomic_resolution=_as_int(data.get("atomicResolution") or data.get("atomic_resolution")) or -10,
                quantum_conversion_exponent=_as_int(
                    data.get("quantumConversionExponent") or data.get("quantum_conversion_exponent")
                )
                or -9,
            )
            self._market_by_symbol[symbol] = info
            self._market_by_clob_pair[clob_pair_id] = info

    async def _run_grpc(self) -> None:
        grpc = self._sdk.grpc_mod
        query_pb2 = self._sdk.stream_query_pb2
        query_grpc = self._sdk.stream_query_pb2_grpc
        sub_pb2 = self._sdk.subaccount_pb2
        json_format = self._sdk.json_format_mod

        node_target = (self.network.node_grpc_url or "").replace("https://", "").replace("http://", "")
        if not node_target:
            raise RuntimeError("node_grpc_url is required for full-node streaming")

        subaccounts = []
        if self.credentials.address:
            subaccounts = [
                sub_pb2.SubaccountId(
                    owner=self.credentials.address,
                    number=self.credentials.subaccount_number,
                )
            ]
        clob_pair_ids = [info.clob_pair_id for info in self._market_by_symbol.values()]
        request = query_pb2.StreamOrderbookUpdatesRequest(
            clob_pair_id=clob_pair_ids,
            subaccount_ids=subaccounts,
        )

        async with grpc.aio.insecure_channel(node_target) as channel:
            stub = query_grpc.QueryStub(channel)
            async for response in stub.StreamOrderbookUpdates(request):
                data = json_format.MessageToDict(response, preserving_proto_field_name=True)
                await self._process_response_dict(data)

    async def _run_websocket(self) -> None:
        if not self.websocket_url:
            raise RuntimeError("full_node_stream.websocket_url is required when transport=websocket")
        async with websockets.connect(self.websocket_url, ping_interval=20) as ws:
            async for raw in ws:
                data = json.loads(raw)
                await self._process_response_dict(data)

    async def _process_response_dict(self, payload: dict[str, Any]) -> None:
        await self.bus.publish(Event(event_type=EventType.RAW, payload=payload, source="dydx.fullnode"))
        updates = payload.get("updates") or []
        for update in updates:
            if not isinstance(update, dict):
                continue
            if "orderbook_update" in update:
                await self._handle_orderbook_update(update["orderbook_update"])
            elif "order_fill" in update:
                await self._handle_order_fill(update["order_fill"], exec_mode=update.get("exec_mode"))
            elif "subaccount_update" in update:
                await self._handle_subaccount_update(update["subaccount_update"])
            elif "taker_order" in update:
                await self.bus.publish(
                    Event(event_type=EventType.TRADE, payload=update["taker_order"], source="dydx.fullnode")
                )

    async def _handle_orderbook_update(self, payload: dict[str, Any]) -> None:
        updates = payload.get("updates") or []
        changed_cpid: int | None = None
        for item in updates:
            if not isinstance(item, dict):
                continue
            if "order_place" in item:
                changed_cpid = self._books.apply_order_place(item["order_place"])
            elif "order_update" in item:
                changed_cpid = self._books.apply_order_update(item["order_update"])
            elif "order_remove" in item:
                changed_cpid = self._books.apply_order_remove(item["order_remove"])
        if changed_cpid is None:
            return
        info = self._market_by_clob_pair.get(changed_cpid)
        if info is None:
            return
        bid_subticks, ask_subticks, bid_quantums, ask_quantums = self._books.best_quotes(changed_cpid)
        top = build_fullnode_top_of_book(
            symbol=info.symbol,
            bid_subticks=bid_subticks,
            ask_subticks=ask_subticks,
            bid_quantums=bid_quantums,
            ask_quantums=ask_quantums,
            atomic_resolution=info.atomic_resolution,
            quantum_conversion_exponent=info.quantum_conversion_exponent,
        )
        if top is None:
            return
        await self.bus.publish(
            Event(
                event_type=EventType.ORDERBOOK,
                payload={
                    "contents": {
                        "bids": [[top.bid, top.bid_size]],
                        "asks": [[top.ask, top.ask_size]],
                    },
                    "channel": "fullnode_orderbook",
                    "snapshot": bool(payload.get("snapshot")),
                    "clob_pair_id": changed_cpid,
                },
                source="dydx.fullnode",
            )
        )

    async def _handle_order_fill(self, payload: dict[str, Any], exec_mode: Any = None) -> None:
        fills = payload.get("fills") or payload.get("fill") or []
        if isinstance(fills, dict):
            fills = [fills]
        if not isinstance(fills, list):
            fills = []
        for item in fills:
            if not isinstance(item, dict):
                continue
            cpid = _as_int(item.get("clob_pair_id"))
            info = self._market_by_clob_pair.get(cpid or -1)
            if info is None:
                continue
            subticks = _as_int(item.get("subticks")) or 0
            quantums = _as_int(item.get("quantums")) or 0
            price = subticks_to_price(subticks, info.atomic_resolution, info.quantum_conversion_exponent)
            size = quantums_to_size(quantums, info.atomic_resolution)
            await self.bus.publish(
                Event(
                    event_type=EventType.TRADE,
                    payload={
                        "symbol": info.symbol,
                        "price": price,
                        "size": size,
                        "exec_mode": exec_mode,
                        **item,
                    },
                    source="dydx.fullnode",
                )
            )

    async def _handle_subaccount_update(self, payload: dict[str, Any]) -> None:
        perpetuals = payload.get("perpetual_positions") or []
        if isinstance(perpetuals, dict):
            perpetuals = list(perpetuals.values())
        for item in perpetuals:
            if not isinstance(item, dict):
                continue
            perp_id = _as_int(item.get("perpetual_id") or item.get("id"))
            if perp_id is None:
                continue
            info = self._market_by_clob_pair.get(perp_id)
            if info is None:
                continue
            size = quantums_to_size(_as_int(item.get("quantums")) or 0, info.atomic_resolution)
            await self.bus.publish(
                Event(
                    event_type=EventType.POSITION,
                    payload={
                        "symbol": info.symbol,
                        "size": size,
                        "entryPrice": 0.0,
                        **item,
                    },
                    source="dydx.fullnode",
                )
            )
        assets = payload.get("asset_positions") or []
        if isinstance(assets, dict):
            assets = list(assets.values())
        quote_balance = 0.0
        for item in assets:
            if not isinstance(item, dict):
                continue
            if str(item.get("asset_id")) == "0":
                quote_balance = quantums_to_size(_as_int(item.get("quantums")) or 0, -6)
        await self.bus.publish(
            Event(
                event_type=EventType.BALANCE,
                payload={
                    "equity_usd": quote_balance,
                    "free_collateral_usd": quote_balance,
                    "quote_balance_usd": quote_balance,
                    "subaccount_update": payload,
                },
                source="dydx.fullnode",
            )
        )


def _as_int(value: Any) -> int | None:
    try:
        if value in (None, ""):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _order_id_string(order_id: dict[str, Any]) -> str:
    parts = [
        str(order_id.get("owner") or order_id.get("owner_address") or ""),
        str(order_id.get("subaccount_number") or order_id.get("number") or 0),
        str(order_id.get("client_id") or 0),
        str(order_id.get("clob_pair_id") or 0),
        str(order_id.get("order_flags") or 0),
    ]
    return ":".join(parts)
