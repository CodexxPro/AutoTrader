from __future__ import annotations

from hydra_scalp.adapters.base import TradingAdapter
from hydra_scalp.core.models import OrderIntent


class ExecutionService:
    def __init__(self, adapter: TradingAdapter) -> None:
        self.adapter = adapter

    async def submit(self, intent: OrderIntent) -> dict:
        return await self.adapter.place_order(intent)

    async def cancel(self, client_order_id: str, symbol: str) -> dict:
        return await self.adapter.cancel_order(client_order_id=client_order_id, symbol=symbol)
