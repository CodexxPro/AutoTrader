from __future__ import annotations

from hydra_scalp.adapters.dydx.account import DydxAccountClient
from hydra_scalp.adapters.dydx.client import DydxNetworkConfig
from hydra_scalp.adapters.dydx.full_node_stream import DydxFullNodeStream
from hydra_scalp.adapters.dydx.market_data import DydxMarketDataStream
from hydra_scalp.adapters.dydx.private_stream import DydxPrivateStream
from hydra_scalp.adapters.dydx.sdk import DydxCredentials
from hydra_scalp.adapters.dydx.trading import DydxTradingClient
from hydra_scalp.core.bus import EventBus


class DydxAdapterBundle:
    def __init__(
        self,
        network: DydxNetworkConfig,
        credentials: DydxCredentials,
        bus: EventBus,
        live_mode: bool,
        *,
        symbols: list[str] | None = None,
        full_node_enabled: bool = False,
        full_node_transport: str = "grpc",
        full_node_websocket_url: str | None = None,
    ) -> None:
        symbol_list = symbols or [network.symbol]
        self.market_data = DydxMarketDataStream(ws_url=network.indexer_ws_url, symbol=network.symbol, bus=bus)
        self.private_stream = DydxPrivateStream(network=network, credentials=credentials, bus=bus)
        self.trading = DydxTradingClient(
            network=network,
            credentials=credentials,
            live_mode=live_mode,
        )
        self.account = DydxAccountClient(network=network, credentials=credentials)
        self.full_node = DydxFullNodeStream(
            network=network,
            credentials=credentials,
            bus=bus,
            symbols=symbol_list,
            enabled=full_node_enabled,
            transport=full_node_transport,
            websocket_url=full_node_websocket_url,
        )
