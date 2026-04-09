from __future__ import annotations

import asyncio
import json
import ssl
from typing import Any

import websockets

from hydra_scalp.adapters.base import MarketDataAdapter
from hydra_scalp.adapters.dydx.parsing import extract_funding_snapshot, extract_market_metadata
from hydra_scalp.adapters.dydx.sdk import DydxSdk, DydxSdkUnavailable
from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.events import Event, EventType
from hydra_scalp.infra.logging import get_logger


class _OrderBookState:
    def __init__(self) -> None:
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}

    def apply(self, message: dict[str, Any]) -> dict[str, Any] | None:
        contents = message.get("contents") or message
        updated = False
        if isinstance(contents, list):
            for item in contents:
                if isinstance(item, dict):
                    updated = self._apply_side_updates(item) or updated
        elif isinstance(contents, dict):
            updated = self._apply_side_updates(contents)
        if not updated:
            return None

        best_bid = self._best_bid()
        best_ask = self._best_ask()
        if best_bid is None or best_ask is None:
            return None

        return {
            **message,
            "contents": {
                "bids": [[self._format_price(best_bid[0]), self._format_size(best_bid[1])]],
                "asks": [[self._format_price(best_ask[0]), self._format_size(best_ask[1])]],
            },
        }

    def _apply_side_updates(self, payload: dict[str, Any]) -> bool:
        updated = False
        for side, book in (("bids", self.bids), ("asks", self.asks)):
            levels = payload.get(side)
            if not isinstance(levels, list):
                continue
            for level in levels:
                parsed = self._coerce_level(level)
                if parsed is None:
                    continue
                price, size = parsed
                if size <= 0:
                    book.pop(price, None)
                else:
                    book[price] = size
                updated = True
        return updated

    @staticmethod
    def _coerce_level(level: Any) -> tuple[float, float] | None:
        if isinstance(level, (list, tuple)) and len(level) >= 2:
            try:
                return float(level[0]), float(level[1])
            except (TypeError, ValueError):
                return None
        if isinstance(level, dict):
            try:
                return float(level["price"]), float(level["size"])
            except (KeyError, TypeError, ValueError):
                return None
        return None

    def _best_bid(self) -> tuple[float, float] | None:
        if not self.bids:
            return None
        price = max(self.bids)
        return price, self.bids[price]

    def _best_ask(self) -> tuple[float, float] | None:
        if not self.asks:
            return None
        price = min(self.asks)
        return price, self.asks[price]

    @staticmethod
    def _format_price(price: float) -> str:
        return f"{price:.16g}"

    @staticmethod
    def _format_size(size: float) -> str:
        return f"{size:.16g}"


class DydxMarketDataStream(MarketDataAdapter):
    def __init__(self, ws_url: str, symbol: str, bus: EventBus) -> None:
        self.ws_url = ws_url
        self.symbol = symbol
        self.bus = bus
        self.log = get_logger(__name__)
        self._sdk = DydxSdk()
        self._first_message_logged = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._book = _OrderBookState()

    async def stream(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.log.info("market_data_stream_starting", symbol=self.symbol, ws=self.ws_url)
        try:
            await self._stream_via_sdk()
            return
        except DydxSdkUnavailable:
            self.log.info("market_data_sdk_unavailable_fallback")
        await self._stream_via_raw_ws()

    async def _stream_via_sdk(self) -> None:
        self.log.info("market_data_sdk_connecting", symbol=self.symbol, ws=self.ws_url)
        socket = self._sdk.make_indexer_socket(
            self.ws_url,
            on_message=self._on_message,
            on_open=self._on_open,
        )
        while True:
            try:
                await asyncio.to_thread(socket.run_forever, sslopt={"cert_reqs": ssl.CERT_NONE})
            except Exception as exc:  # pragma: no cover - network path
                self.log.warning("market_data_reconnect", error=str(exc), symbol=self.symbol)
                await asyncio.sleep(3)

    def _on_open(self, ws: object) -> None:
        ws.order_book.subscribe(self.symbol, batched=False)
        ws.trades.subscribe(self.symbol, batched=False)
        ws.markets.subscribe(batched=False)
        self.log.info("market_data_connected", symbol=self.symbol, ws=self.ws_url)

    def _on_message(self, ws: object, message: dict) -> None:
        if not self._first_message_logged:
            channel = (message.get("channel") or "").lower()
            self.log.info("market_data_first_message", symbol=self.symbol, channel=channel or "unknown")
            self._first_message_logged = True
        self._schedule_dispatch(message, source="dydx.market_data")

    def _schedule_dispatch(self, message: dict, *, source: str) -> None:
        if self._loop is None or self._loop.is_closed():
            self.log.warning("market_data_dispatch_skipped", reason="missing_event_loop")
            return
        try:
            self._loop.call_soon_threadsafe(self._create_dispatch_task, message, source)
        except RuntimeError:
            self.log.info("market_data_dispatch_skipped", reason="event_loop_closed")

    def _create_dispatch_task(self, message: dict, source: str) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        asyncio.create_task(self._dispatch_message(message, source=source))

    async def _dispatch_message(self, message: dict, source: str) -> None:
        try:
            channel = (message.get("channel") or "").lower()
            if "market" in channel:
                market = extract_market_metadata(self.symbol, message)
                if market is not None:
                    await self.bus.publish(
                        Event(
                            event_type=EventType.MARKET,
                            payload=market,
                            source=source,
                        )
                    )
                funding = extract_funding_snapshot(self.symbol, message)
                if funding is not None:
                    await self.bus.publish(
                        Event(
                            event_type=EventType.FUNDING,
                            payload={
                                "symbol": funding.symbol,
                                "nextFundingRate": funding.next_funding_rate,
                                "oraclePrice": funding.oracle_price,
                                "nextFundingAt": funding.next_funding_at.isoformat() if funding.next_funding_at else None,
                                "effectiveAt": funding.effective_at.isoformat() if funding.effective_at else None,
                                **funding.raw,
                            },
                            source=source,
                        )
                    )
                return
            if "trade" in channel:
                await self.bus.publish(Event(event_type=EventType.TRADE, payload=message, source=source))
                return

            normalized = self._book.apply(message)
            if normalized is None:
                return
            await self.bus.publish(Event(event_type=EventType.ORDERBOOK, payload=normalized, source=source))
        except Exception as exc:
            self.log.warning("market_data_dispatch_failed", symbol=self.symbol, error=str(exc))

    async def _stream_via_raw_ws(self) -> None:
        while True:
            try:
                self.log.info("market_data_raw_ws_connecting", symbol=self.symbol, ws=self.ws_url)
                async with websockets.connect(self.ws_url, ping_interval=20) as ws:
                    for payload in (
                        {"type": "subscribe", "channel": "v4_orderbook", "id": self.symbol, "batched": False},
                        {"type": "subscribe", "channel": "v4_trades", "id": self.symbol, "batched": False},
                        {"type": "subscribe", "channel": "v4_markets", "batched": False},
                    ):
                        await ws.send(json.dumps(payload))
                    self.log.info("market_data_connected", symbol=self.symbol, ws=self.ws_url)
                    async for raw in ws:
                        data = json.loads(raw)
                        await self._dispatch_message(data, source="dydx.market_data.raw")
            except Exception as exc:  # pragma: no cover - network path
                self.log.warning("market_data_reconnect", error=str(exc), symbol=self.symbol)
                await asyncio.sleep(3)
