from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class TradeTelemetry:
    timestamp: datetime = field(default_factory=utcnow)
    symbol: str = ""
    state: str = ""
    spread_bps: float = 0.0
    bid_size: float = 0.0
    ask_size: float = 0.0
    expected_move_bps: float = 0.0
    entry_reason: str = ""
    exit_reason: str = ""
    regime: str = ""
    setup: str = ""
    trigger: str = ""
    maker_entry: bool = True
    actual_fee_usd: float = 0.0
    realized_pnl_usd: float = 0.0
    realized_pnl_net_usd: float = 0.0
    hold_seconds: float = 0.0
    mae_bps: float = 0.0
    mfe_bps: float = 0.0
    tp1_hit: bool = False
    tp2_hit: bool = False


class TelemetryStore:
    def __init__(self) -> None:
        self.trades: list[TradeTelemetry] = []
        self.events: list[dict[str, Any]] = []

    def record_trade(self, trade: TradeTelemetry) -> None:
        self.trades.append(trade)

    def record_event(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def export(self, directory: str | Path) -> None:
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        trades_path = path / "trades.json"
        events_path = path / "events.json"
        report_path = path / "daily_report.json"
        csv_path = path / "trades.csv"
        trades_payload = [_json_safe(asdict(trade)) for trade in self.trades]
        events_payload = [_json_safe(event) for event in self.events]
        trades_path.write_text(json.dumps(trades_payload, indent=2), encoding="utf-8")
        events_path.write_text(json.dumps(events_payload, indent=2), encoding="utf-8")
        report_path.write_text(json.dumps(_json_safe(self.report()), indent=2), encoding="utf-8")
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(trades_payload[0].keys()) if trades_payload else ["timestamp"])
            writer.writeheader()
            for row in trades_payload:
                writer.writerow(row)

    def report(self) -> dict[str, Any]:
        total = len(self.trades)
        wins = [trade for trade in self.trades if trade.realized_pnl_net_usd > 0]
        losses = [trade for trade in self.trades if trade.realized_pnl_net_usd < 0]
        return {
            "trade_count": total,
            "win_rate": 0.0 if total == 0 else len(wins) / total,
            "average_net_win_usd": 0.0 if not wins else sum(t.realized_pnl_net_usd for t in wins) / len(wins),
            "average_net_loss_usd": 0.0 if not losses else sum(t.realized_pnl_net_usd for t in losses) / len(losses),
            "expectancy_per_trade_usd": 0.0 if total == 0 else sum(t.realized_pnl_net_usd for t in self.trades) / total,
            "maker_fill_ratio": 0.0 if total == 0 else sum(1 for t in self.trades if t.maker_entry) / total,
            "tp1_hit_rate": 0.0 if total == 0 else sum(1 for t in self.trades if t.tp1_hit) / total,
            "tp2_hit_rate": 0.0 if total == 0 else sum(1 for t in self.trades if t.tp2_hit) / total,
        }


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value
