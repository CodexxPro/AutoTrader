from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

from hydra_scalp.adapters.dydx.client import DydxNetworkConfig
from hydra_scalp.adapters.dydx.parsing import normalize_balance, normalize_fill, normalize_order_state, normalize_position
from hydra_scalp.adapters.dydx.sdk import DydxCredentials, DydxSdk, DydxSdkUnavailable
from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.events import Event, EventType
from hydra_scalp.infra.logging import get_logger


class DydxPrivateStream:
    """Subaccount stream via the dYdX indexer websocket."""

    def __init__(self, network: DydxNetworkConfig, credentials: DydxCredentials, bus: EventBus) -> None:
        self.network = network
        self.credentials = credentials
        self.bus = bus
        self.log = get_logger(__name__)
        self._sdk = DydxSdk()
        self._first_message_logged = False
        self._loop: asyncio.AbstractEventLoop | None = None

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        if not self.credentials.address:
            self.log.info("private_stream_disabled", reason="missing_address")
            while True:
                await asyncio.sleep(3600)

        try:
            self.log.info(
                "private_stream_connecting",
                ws=self.network.indexer_ws_url,
                subaccount_number=self.credentials.subaccount_number,
            )
            socket = self._sdk.make_indexer_socket(
                self.network.indexer_ws_url,
                on_message=self._on_message,
                on_open=self._on_open,
            )
        except DydxSdkUnavailable:
            self.log.info("private_stream_sdk_unavailable")
            while True:
                await asyncio.sleep(3600)

        while True:
            try:
                await asyncio.to_thread(socket.run_forever)
            except Exception as exc:  # pragma: no cover - network path
                self.log.warning("private_stream_reconnect", error=str(exc))
                await asyncio.sleep(3)

    def _on_open(self, ws: object) -> None:
        ws.subaccounts.subscribe(
            address=self.credentials.address,
            subaccount_number=self.credentials.subaccount_number,
        )
        self.log.info(
            "private_stream_subscribed",
            address=self.credentials.address,
            subaccount_number=self.credentials.subaccount_number,
        )

    def _on_message(self, ws: object, message: dict) -> None:
        if not self._first_message_logged:
            channel = (message.get("channel") or "").lower()
            self.log.info("private_stream_first_message", channel=channel or "unknown")
            self._first_message_logged = True
        self._schedule_publish(message)

    def _schedule_publish(self, message: dict[str, Any]) -> None:
        if self._loop is None or self._loop.is_closed():
            self.log.warning("private_stream_publish_skipped", reason="missing_event_loop")
            return
        try:
            self._loop.call_soon_threadsafe(self._create_publish_task, message)
        except RuntimeError:
            self.log.info("private_stream_publish_skipped", reason="event_loop_closed")

    def _create_publish_task(self, message: dict[str, Any]) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        asyncio.create_task(self._publish(message))

    async def _publish(self, message: dict[str, Any]) -> None:
        try:
            await self.bus.publish(Event(event_type=EventType.RAW, payload=message, source="dydx.private_stream"))
            for item in self._iter_payload_items(message):
                balance = normalize_balance(item)
                if balance is not None:
                    await self.bus.publish(
                        Event(
                            event_type=EventType.BALANCE,
                            payload={
                                "equity_usd": balance.equity_usd,
                                "free_collateral_usd": balance.free_collateral_usd,
                                "quote_balance_usd": balance.quote_balance_usd,
                                "updated_at": balance.ts.isoformat(),
                                "raw": balance.raw,
                            },
                            source="dydx.private_stream",
                        )
                    )
                position = normalize_position(item)
                if position is not None:
                    await self.bus.publish(
                        Event(
                            event_type=EventType.POSITION,
                            payload={
                                "symbol": position.symbol,
                                "size": position.size,
                                "entryPrice": position.entry_price,
                                "markPrice": position.mark_price,
                                "updatedAt": position.updated_at.isoformat(),
                                **position.raw,
                            },
                            source="dydx.private_stream",
                        )
                    )
                order = normalize_order_state(item)
                if order is not None:
                    await self.bus.publish(
                        Event(
                            event_type=EventType.ORDER_STATE,
                            payload=order.raw | {
                                "client_order_id": order.client_order_id,
                                "symbol": order.symbol,
                                "filled_size": order.filled_size,
                                "status": order.status.value,
                            },
                            source="dydx.private_stream",
                        )
                    )
                fill = normalize_fill(item)
                if fill is not None:
                    await self.bus.publish(
                        Event(
                            event_type=EventType.FILL,
                            payload=fill.raw | {
                                "symbol": fill.symbol,
                                "size": fill.size,
                                "price": fill.price,
                                "fee_usd": fill.fee_usd,
                                "client_order_id": fill.client_order_id,
                                "fill_id": fill.fill_id,
                            },
                            source="dydx.private_stream",
                        )
                    )
        except Exception as exc:
            self.log.warning("private_stream_publish_failed", error=str(exc))

    def _iter_payload_items(self, message: dict[str, Any]) -> Iterable[dict[str, Any]]:
        contents = message.get("contents") if isinstance(message.get("contents"), dict) else message
        if not isinstance(contents, dict):
            return []
        yielded: list[dict[str, Any]] = [contents]
        for key in ("fills", "orders", "positions", "perpetualPositions", "assetPositions"):
            value = contents.get(key)
            if isinstance(value, list):
                yielded.extend(item for item in value if isinstance(item, dict))
            elif isinstance(value, dict):
                yielded.extend(item for item in value.values() if isinstance(item, dict))
        return yielded
