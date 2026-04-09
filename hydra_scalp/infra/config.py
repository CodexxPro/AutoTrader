from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        match = ENV_PATTERN.fullmatch(value.strip())
        if match:
            return os.getenv(match.group(1), "")
        return value
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


class AppConfig(BaseModel):
    name: str
    env: str


class RuntimeConfig(BaseModel):
    live_mode: bool = False
    mode: str = "paper"
    event_loop: str = "uvloop"
    margin_mode: str = "isolated"


class ExchangeConfig(BaseModel):
    venue: str
    network: str
    symbol: str
    symbols: list[str]
    indexer_rest_url: str
    indexer_ws_url: str
    node_grpc_url: str | None = None
    use_testnet: bool = True


class DydxAuthConfig(BaseModel):
    address: str = ""
    subaccount_number: int = 0
    mnemonic: str = ""
    private_key_hex: str = ""
    order_mode: str = "short_term"
    short_term_good_til_blocks: int = Field(default=10, ge=1)
    stateful_good_til_seconds: int = Field(default=60, ge=1)


class RiskSection(BaseModel):
    starting_equity_usd: float = Field(default=100.0, gt=0)
    starting_free_collateral_usd: float | None = Field(default=None)
    stop_loss_bps: float = Field(default=25.0, gt=0)
    take_profit_bps: float = Field(default=20.0, gt=0)
    max_entry_offset_bps: float = Field(default=25.0, ge=0)
    max_leverage: float = Field(gt=0)
    max_position_notional_usd: float = Field(gt=0)
    max_margin_per_trade_usd: float = Field(default=200.0, gt=0)
    max_daily_loss_pct: float = Field(gt=0)
    max_trade_risk_pct: float = Field(gt=0)
    max_open_positions: int = Field(ge=1)
    cooldown_seconds: int = Field(ge=0)
    same_side_reentry_seconds: int = Field(default=15, ge=0)
    max_spread_bps: float = Field(default=8.0, gt=0)
    min_top_depth: float = Field(default=500.0, gt=0)
    max_data_staleness_ms: int = Field(default=1500, ge=0)
    max_order_failures: int = Field(default=2, ge=0)
    max_consecutive_losses: int = Field(default=3, ge=0)
    max_protection_failures: int = Field(default=2, ge=0)
    max_disconnects_per_10m: int = Field(default=2, ge=0)
    max_abnormal_fills_per_10m: int = Field(default=3, ge=0)


class MakerScalpSection(BaseModel):
    min_spread_bps: float
    min_book_imbalance: float
    max_realized_vol_bps: float
    min_expected_edge_bps: float
    order_ttl_ms: int
    time_stop_seconds: int
    min_volume_1m: float = Field(default=10_000.0, ge=0)
    min_atr_bps: float = Field(default=12.0, ge=0)
    max_atr_bps: float = Field(default=120.0, ge=0)
    min_delta_ratio_30s: float = Field(default=0.05, ge=0)
    trend_ema_spread_bps: float = Field(default=2.0, ge=0)
    maker_fee_bps: float = Field(default=0.5, ge=0)
    slippage_bps: float = Field(default=0.5, ge=0)
    edge_multiple: float = Field(default=3.0, ge=0)


class TelemetryConfig(BaseModel):
    enabled: bool = True
    export_dir: str = "data/reports"


class StrategySection(BaseModel):
    name: str
    maker_scalp: MakerScalpSection


class PersistenceConfig(BaseModel):
    db_url: str


class AlertsConfig(BaseModel):
    webhook_url: str = ""
    enabled: bool = False


class SupervisorConfig(BaseModel):
    llm_enabled: bool = False
    model: str = "gpt-5.4"


class RecordingConfig(BaseModel):
    enabled: bool = False
    path: str = ""


class ReplayConfig(BaseModel):
    enabled: bool = False
    path: str = ""
    speed: float = Field(default=1.0, gt=0)
    loop: bool = False


class FundingConfig(BaseModel):
    enabled: bool = True
    max_abs_funding_rate_bps: float = Field(default=8.0, ge=0)
    avoid_before_funding_seconds: int = Field(default=300, ge=0)
    avoid_after_funding_seconds: int = Field(default=45, ge=0)
    settlement_interval_seconds: int = Field(default=3600, ge=1)
    min_edge_over_funding_bps: float = Field(default=1.0, ge=0)
    allow_missing_funding_snapshot: bool = True


class ReconciliationConfig(BaseModel):
    enabled: bool = True
    interval_seconds: float = Field(default=5.0, gt=0)
    bootstrap_on_start: bool = True
    balance_tolerance_usd: float = Field(default=1.0, ge=0)
    position_size_tolerance: float = Field(default=1e-9, ge=0)
    position_price_tolerance: float = Field(default=1e-6, ge=0)
    order_size_tolerance: float = Field(default=1e-9, ge=0)
    fills_limit: int = Field(default=100, ge=1)


class FullNodeStreamConfig(BaseModel):
    enabled: bool = False
    transport: str = "grpc"
    websocket_url: str = ""


class Settings(BaseModel):
    app: AppConfig
    runtime: RuntimeConfig
    exchange: ExchangeConfig
    dydx_auth: DydxAuthConfig = Field(default_factory=DydxAuthConfig)
    risk: RiskSection
    strategy: StrategySection
    persistence: PersistenceConfig
    alerts: AlertsConfig
    supervisor: SupervisorConfig
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    recording: RecordingConfig = Field(default_factory=RecordingConfig)
    replay: ReplayConfig = Field(default_factory=ReplayConfig)
    funding: FundingConfig = Field(default_factory=FundingConfig)
    reconciliation: ReconciliationConfig = Field(default_factory=ReconciliationConfig)
    full_node_stream: FullNodeStreamConfig = Field(default_factory=FullNodeStreamConfig)


def load_settings(path: str | Path) -> Settings:
    data = yaml.safe_load(Path(path).read_text())
    expanded = _expand_env(data)
    return Settings(**expanded)
