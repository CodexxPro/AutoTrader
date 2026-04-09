from __future__ import annotations

from hydra_scalp.adapters.base import AccountAdapter
from hydra_scalp.adapters.dydx.client import DydxNetworkConfig, DydxRestClient
from hydra_scalp.adapters.dydx.sdk import DydxCredentials
from hydra_scalp.infra.logging import get_logger


class DydxAccountClient(AccountAdapter):
    def __init__(self, network: DydxNetworkConfig, credentials: DydxCredentials) -> None:
        self.network = network
        self.credentials = credentials
        self.rest = DydxRestClient(network)
        self.log = get_logger(__name__)

    async def get_balance(self) -> dict:
        if not self.credentials.address:
            self.log.info("get_balance_unconfigured")
            return {
                "equity_usd": 0.0,
                "free_collateral_usd": 0.0,
            }
        subaccount = await self.rest.get_subaccount(
            self.credentials.address,
            self.credentials.subaccount_number,
        )
        data = subaccount.get("subaccount") or subaccount
        equity = float(
            data.get("equity")
            or data.get("equityUsd")
            or data.get("quoteBalance")
            or data.get("equity_usd")
            or 0.0
        )
        free_collateral = float(
            data.get("freeCollateral")
            or data.get("freeCollateralUsd")
            or data.get("quoteBalance")
            or data.get("free_collateral_usd")
            or 0.0
        )
        return {
            "equity_usd": equity,
            "free_collateral_usd": free_collateral,
            "quote_balance_usd": float(data.get("quoteBalance") or data.get("quote_balance") or free_collateral),
            "subaccount": data,
            "raw": subaccount,
        }
