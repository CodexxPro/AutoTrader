from __future__ import annotations

from abc import ABC, abstractmethod

from hydra_scalp.core.models import MarketStats, OrderBookTop, Signal


class Strategy(ABC):
    name: str

    @abstractmethod
    def on_orderbook(self, top: OrderBookTop, stats: MarketStats) -> Signal | None:
        raise NotImplementedError
