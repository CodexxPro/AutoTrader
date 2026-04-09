from __future__ import annotations

from abc import ABC, abstractmethod

from hydra_scalp.core.models import OrderIntent


class MarketDataAdapter(ABC):
    @abstractmethod
    async def stream(self) -> None:
        raise NotImplementedError


class AccountAdapter(ABC):
    @abstractmethod
    async def get_balance(self) -> dict:
        raise NotImplementedError


class TradingAdapter(ABC):
    @abstractmethod
    async def place_order(self, intent: OrderIntent) -> dict:
        raise NotImplementedError

    @abstractmethod
    async def cancel_order(self, client_order_id: str, symbol: str) -> dict:
        raise NotImplementedError
