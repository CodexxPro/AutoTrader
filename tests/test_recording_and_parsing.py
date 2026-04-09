from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from hydra_scalp.adapters.dydx.market_data import _OrderBookState
from hydra_scalp.adapters.dydx.parsing import (
    extract_market_metadata,
    extract_top_of_book,
    normalize_balance,
)
from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.events import Event, EventType
from hydra_scalp.core.recording import JsonlEventRecorder, ReplayMarketDataStream


def test_extract_top_of_book_from_batched_contents() -> None:
    message = {
        "contents": [
            {"bids": [["100.5", "2.0"]]},
            {"asks": [["101.0", "1.5"]]},
        ]
    }
    top = extract_top_of_book("BTC-USD", message)
    assert top is not None
    assert top.bid == 100.5
    assert top.ask == 101.0
    assert top.bid_size == 2.0
    assert top.ask_size == 1.5


def test_extract_market_metadata_from_market_channel_payload() -> None:
    message = {
        "channel": "v4_markets",
        "contents": {
            "BTC-USD": {
                "ticker": "BTC-USD",
                "clobPairId": "1",
                "oraclePrice": "68000",
            }
        },
    }

    market = extract_market_metadata("BTC-USD", message)

    assert market is not None
    assert market["ticker"] == "BTC-USD"
    assert market["clobPairId"] == "1"


def test_normalize_balance_ignores_non_balance_payloads() -> None:
    payload = {
        "channel": "v4_subaccounts",
        "contents": {
            "orders": [{"id": "abc"}],
            "positions": [{"ticker": "BTC-USD", "size": "0.1"}],
        },
    }

    balance = normalize_balance(payload)

    assert balance is None


def test_orderbook_state_maintains_top_of_book_across_partial_deltas() -> None:
    book = _OrderBookState()

    top = book.apply(
        {
            "channel": "v4_orderbook",
            "contents": {
                "bids": [["100.5", "2.0"]],
                "asks": [["101.0", "1.5"]],
            },
        }
    )
    assert top is not None
    assert top["contents"]["bids"][0] == ["100.5", "2"]
    assert top["contents"]["asks"][0] == ["101", "1.5"]

    top = book.apply(
        {
            "channel": "v4_orderbook",
            "contents": [{"asks": [["100.8", "3.0"]]}],
        }
    )
    assert top is not None
    assert top["contents"]["bids"][0] == ["100.5", "2"]
    assert top["contents"]["asks"][0] == ["100.8", "3"]

    top = book.apply(
        {
            "channel": "v4_orderbook",
            "contents": [{"bids": [["100.5", "0"]]}],
        }
    )
    assert top is None


async def test_recorder_and_replay_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    bus = EventBus()
    recorder = JsonlEventRecorder(path)
    recorder.attach(bus)

    captured: list[Event] = []

    async def capture(event: Event) -> None:
        captured.append(event)

    replay_bus = EventBus()
    replay_bus.subscribe(EventType.ORDERBOOK, capture)

    await bus.publish(
        Event(
            event_type=EventType.ORDERBOOK,
            payload={"contents": {"bids": [["100", "1"]], "asks": [["101", "1"]]}},
            source="unit-test",
        )
    )

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["event_type"] == EventType.ORDERBOOK.value

    await ReplayMarketDataStream(replay_bus, path, speed=1000.0).stream()
    assert len(captured) == 1
    assert captured[0].payload["contents"]["bids"][0][0] == "100"


async def test_recorder_serializes_sdk_style_payloads(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    bus = EventBus()
    recorder = JsonlEventRecorder(path)
    recorder.attach(bus)

    await bus.publish(
        Event(
            event_type=EventType.ORDERBOOK,
            payload={
                "price": Decimal("100.25"),
                "observed_at": datetime(2026, 4, 6, tzinfo=timezone.utc),
            },
            source="unit-test",
        )
    )

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["payload"]["price"] == "100.25"
    assert rows[0]["payload"]["observed_at"] == "2026-04-06T00:00:00+00:00"
