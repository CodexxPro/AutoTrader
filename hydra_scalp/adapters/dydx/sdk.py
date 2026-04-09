from __future__ import annotations

import importlib
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from hydra_scalp.infra.logging import get_logger


class DydxSdkUnavailable(RuntimeError):
    pass


@dataclass(slots=True)
class DydxCredentials:
    address: str = ""
    subaccount_number: int = 0
    mnemonic: str = ""
    private_key_hex: str = ""
    order_mode: str = "short_term"
    short_term_good_til_blocks: int = 10
    stateful_good_til_seconds: int = 60

    @property
    def is_configured(self) -> bool:
        return bool(self.address and (self.mnemonic or self.private_key_hex))


class DydxSdk:
    """Lazy loader around the official async dYdX v4 Python SDK.

    The package is optional so the scaffold can still run in simulation/replay
    mode on machines where the SDK is not installed.
    """

    def __init__(self) -> None:
        self.log = get_logger(__name__)
        self._cache: dict[str, Any] = {}

    def _import(self, module_name: str) -> Any:
        if module_name in self._cache:
            return self._cache[module_name]
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:  # pragma: no cover - env-specific import failure
            raise DydxSdkUnavailable(
                "dYdX SDK is unavailable. Install hydra-scalp-dydx[dydx,fullnode] and avoid the "
                "compromised dydx-v4-client==1.1.5.post1 release."
            ) from exc
        self._cache[module_name] = module
        return module

    @cached_property
    def package(self) -> Any:
        return self._import("dydx_v4_client")

    @cached_property
    def network_mod(self) -> Any:
        return self._import("dydx_v4_client.network")

    @cached_property
    def indexer_rest_mod(self) -> Any:
        return self._import("dydx_v4_client.indexer.rest.indexer_client")

    @cached_property
    def indexer_ws_mod(self) -> Any:
        return self._import("dydx_v4_client.indexer.socket.websocket")

    @cached_property
    def node_client_mod(self) -> Any:
        return self._import("dydx_v4_client.node.client")

    @cached_property
    def node_market_mod(self) -> Any:
        return self._import("dydx_v4_client.node.market")

    @cached_property
    def wallet_mod(self) -> Any:
        return self._import("dydx_v4_client.wallet")

    @cached_property
    def key_pair_mod(self) -> Any:
        return self._import("dydx_v4_client.key_pair")

    @cached_property
    def rest_constants_mod(self) -> Any:
        return self._import("dydx_v4_client.indexer.rest.constants")

    @cached_property
    def order_pb2(self) -> Any:
        return self._import("v4_proto.dydxprotocol.clob.order_pb2")

    @cached_property
    def grpc_mod(self) -> Any:
        return self._import("grpc")

    @cached_property
    def json_format_mod(self) -> Any:
        return self._import("google.protobuf.json_format")

    @cached_property
    def stream_query_pb2(self) -> Any:
        return self._import("v4_proto.dydxprotocol.clob.query_pb2")

    @cached_property
    def stream_query_pb2_grpc(self) -> Any:
        return self._import("v4_proto.dydxprotocol.clob.query_pb2_grpc")

    @cached_property
    def subaccount_pb2(self) -> Any:
        return self._import("v4_proto.dydxprotocol.subaccounts.subaccount_pb2")

    def make_network(
        self,
        *,
        use_testnet: bool,
        rest_indexer: str,
        websocket_indexer: str,
        node_url: str | None,
    ) -> Any:
        network_mod = self.network_mod
        clean_node_url = (node_url or "").replace("https://", "").replace("http://", "")
        if use_testnet:
            if clean_node_url or rest_indexer or websocket_indexer:
                return network_mod.make_testnet(
                    node_url=clean_node_url or None,
                    rest_indexer=rest_indexer or None,
                    websocket_indexer=websocket_indexer or None,
                )
            return network_mod.TESTNET
        return network_mod.make_mainnet(
            node_url=clean_node_url,
            rest_indexer=rest_indexer,
            websocket_indexer=websocket_indexer,
        )

    async def make_node_client(self, network: Any) -> Any:
        return await self.node_client_mod.NodeClient.connect(network.node)

    def make_indexer_client(self, network: Any) -> Any:
        return self.indexer_rest_mod.IndexerClient(network.rest_indexer)

    def make_indexer_socket(self, websocket_indexer: str, on_message: Any, on_open: Any = None) -> Any:
        return self.indexer_ws_mod.IndexerSocket(
            websocket_indexer,
            on_message=on_message,
            on_open=on_open,
        )

    async def make_wallet(self, node_client: Any, credentials: DydxCredentials) -> Any:
        if credentials.private_key_hex:
            account = await node_client.get_account(credentials.address)
            return self.wallet_mod.Wallet(
                key=self.key_pair_mod.KeyPair.from_hex(credentials.private_key_hex),
                sequence=account.sequence,
                account_number=account.account_number,
            )
        return await self.wallet_mod.Wallet.from_mnemonic(
            node_client,
            credentials.mnemonic,
            credentials.address,
        )
