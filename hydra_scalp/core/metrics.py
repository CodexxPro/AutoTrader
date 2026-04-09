from __future__ import annotations

from prometheus_client import Counter, Gauge

TRADES = Counter("hydra_trades_total", "Total executed trades", ["symbol"])
PNL = Gauge("hydra_unrealized_pnl_usd", "Unrealized pnl", ["symbol"])
HEARTBEAT = Gauge("hydra_heartbeat", "Trader heartbeat")
