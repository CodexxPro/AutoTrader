from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from hydra_scalp.core.models import (
    Balance,
    Fill,
    FundingSnapshot,
    MarketStats,
    OrderBookTop,
    OrderState,
    OrderStatus,
    OrderType,
    Position,
    Side,
    TradePrint,
    utcnow,
)

USDC_ATOMIC_RESOLUTION = -6


def _dig(data: Any, *keys: str) -> Any:
    current = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _coerce_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in (None, ""):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _coerce_int(value: Any, default: int = 0) -> int:
    try:
        if value in (None, ""):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _coerce_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str):
        candidate = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(candidate)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _status_from_any(value: Any) -> OrderStatus:
    normalized = str(value or "").upper().replace(" ", "_")
    if "PARTIAL" in normalized:
        return OrderStatus.PARTIALLY_FILLED
    if "FILLED" in normalized and "PARTIAL" not in normalized:
        return OrderStatus.FILLED
    if "OPEN" in normalized or "BEST_EFFORT_OPENED" in normalized or normalized == "NEW":
        return OrderStatus.OPEN
    if "CANCEL" in normalized:
        return OrderStatus.CANCELED
    if "EXPIRE" in normalized:
        return OrderStatus.EXPIRED
    if "REJECT" in normalized:
        return OrderStatus.REJECTED
    if normalized:
        return OrderStatus.UNKNOWN
    return OrderStatus.UNKNOWN


def _side_from_any(value: Any, default: Side = Side.BUY) -> Side:
    normalized = str(value or "").upper()
    return Side.SELL if "SELL" in normalized else default


def _coerce_level(level: Any) -> tuple[float, float] | None:
    if isinstance(level, dict):
        price = level.get("price")
        size = level.get("size")
    elif isinstance(level, (list, tuple)) and len(level) >= 2:
        price, size = level[0], level[1]
    else:
        return None
    try:
        return float(price), float(size)
    except (TypeError, ValueError):
        return None


def _first_level(levels: Any) -> tuple[float, float] | None:
    if isinstance(levels, list):
        for level in levels:
            parsed = _coerce_level(level)
            if parsed:
                return parsed
    return None


def extract_top_of_book(symbol: str, message: dict[str, Any]) -> OrderBookTop | None:
    contents = message.get("contents") or message
    if isinstance(contents, list):
        bids: list[Any] = []
        asks: list[Any] = []
        for item in contents:
            if not isinstance(item, dict):
                continue
            if "bids" in item:
                bids.extend(item.get("bids") or [])
            if "asks" in item:
                asks.extend(item.get("asks") or [])
    elif isinstance(contents, dict):
        bids = list(contents.get("bids") or [])
        asks = list(contents.get("asks") or [])
    else:
        return None

    best_bid = _first_level(bids)
    best_ask = _first_level(asks)
    if not best_bid or not best_ask:
        return None
    return OrderBookTop(
        symbol=symbol,
        bid=best_bid[0],
        ask=best_ask[0],
        bid_size=best_bid[1],
        ask_size=best_ask[1],
    )


def extract_funding_snapshot(symbol: str, message: dict[str, Any]) -> FundingSnapshot | None:
    contents = message.get("contents") or message.get("markets") or message
    if not isinstance(contents, dict):
        return None
    market = contents.get(symbol) if symbol in contents else contents
    if not isinstance(market, dict):
        return None
    rate = market.get("nextFundingRate") or market.get("next_funding_rate")
    if rate in (None, ""):
        return None
    return FundingSnapshot(
        symbol=symbol,
        next_funding_rate=_coerce_float(rate),
        oracle_price=_coerce_float(market.get("oraclePrice") or market.get("oracle_price")),
        next_funding_at=_coerce_dt(
            market.get("nextFundingAt")
            or market.get("next_funding_at")
            or market.get("nextFundingTime")
            or market.get("next_funding_time")
        ),
        effective_at=_coerce_dt(
            market.get("effectiveAt")
            or market.get("effective_at")
            or market.get("updatedAt")
            or market.get("updated_at")
        ),
        source="dydx.markets",
        raw=market,
    )


def extract_market_metadata(symbol: str, message: dict[str, Any]) -> dict[str, Any] | None:
    contents = message.get("contents") or message.get("markets") or message
    if not isinstance(contents, dict):
        return None
    market = contents.get(symbol) if symbol in contents else contents
    if not isinstance(market, dict):
        return None
    ticker = market.get("ticker") or market.get("symbol") or symbol
    if str(ticker) != symbol:
        return None
    return market


def normalize_balance(payload: dict[str, Any] | None, fallback_symbol: str | None = None) -> Balance | None:
    if not isinstance(payload, dict):
        return None
    data = payload.get("subaccount") if isinstance(payload.get("subaccount"), dict) else payload
    balance_keys = {
        "equity",
        "equityUsd",
        "equity_usd",
        "freeCollateral",
        "freeCollateralUsd",
        "free_collateral",
        "free_collateral_usd",
        "quoteBalance",
        "quote_balance",
    }
    if not any(key in data for key in balance_keys):
        return None
    equity = _coerce_float(
        data.get("equity")
        or data.get("equityUsd")
        or data.get("equity_usd")
        or data.get("quoteBalance")
        or data.get("quote_balance")
    )
    free = _coerce_float(
        data.get("freeCollateral")
        or data.get("freeCollateralUsd")
        or data.get("free_collateral")
        or data.get("free_collateral_usd")
        or data.get("quoteBalance")
        or data.get("quote_balance")
    )
    quote = _coerce_float(data.get("quoteBalance") or data.get("quote_balance"), default=free)
    ts = _coerce_dt(data.get("updatedAt") or data.get("updated_at") or data.get("createdAt")) or utcnow()
    return Balance(equity_usd=equity, free_collateral_usd=free, quote_balance_usd=quote, ts=ts, raw=payload)


def normalize_position(payload: dict[str, Any] | None) -> Position | None:
    if not isinstance(payload, dict):
        return None
    symbol = payload.get("market") or payload.get("ticker") or payload.get("symbol")
    if not symbol:
        return None
    size = _coerce_float(
        payload.get("size")
        or payload.get("sumOpen")
        or payload.get("netSize")
        or payload.get("quantums")
        or payload.get("position_size")
    )
    entry = _coerce_float(payload.get("entryPrice") or payload.get("entry_price") or payload.get("avgEntryPrice"))
    mark = _coerce_float(payload.get("markPrice") or payload.get("mark_price") or payload.get("oraclePrice"), default=entry)
    if size == 0.0 and _coerce_int(payload.get("quantums")) != 0 and entry == 0:
        size = float(_coerce_int(payload.get("quantums")))
    return Position(
        symbol=str(symbol),
        size=size,
        entry_price=entry,
        mark_price=mark,
        realized_pnl_usd=_coerce_float(payload.get("realizedPnl") or payload.get("realizedPnlUsd") or payload.get("realized_pnl")),
        unrealized_pnl_usd=_coerce_float(payload.get("unrealizedPnl") or payload.get("unrealizedPnlUsd") or payload.get("unrealized_pnl")),
        updated_at=_coerce_dt(payload.get("updatedAt") or payload.get("updated_at") or payload.get("createdAt")) or utcnow(),
        raw=payload,
    )


def normalize_order_state(payload: dict[str, Any] | None) -> OrderState | None:
    if not isinstance(payload, dict):
        return None
    client_order_id = str(
        payload.get("clientId")
        or payload.get("client_id")
        or payload.get("clientOrderId")
        or payload.get("client_order_id")
        or payload.get("id")
        or ""
    )
    symbol = payload.get("market") or payload.get("ticker") or payload.get("symbol")
    if not client_order_id or not symbol:
        return None
    return OrderState(
        client_order_id=client_order_id,
        symbol=str(symbol),
        side=_side_from_any(payload.get("side")),
        order_type=OrderType.MARKET if "MARKET" in str(payload.get("type") or payload.get("orderType") or "").upper() else OrderType.LIMIT,
        size=_coerce_float(payload.get("size") or payload.get("totalSize") or payload.get("remainingSize")),
        price=_coerce_float(payload.get("price"), default=0.0) or None,
        status=_status_from_any(payload.get("status")),
        filled_size=_coerce_float(payload.get("filledSize") or payload.get("totalFilled") or payload.get("filled_size")),
        exchange_order_id=str(payload.get("orderId") or payload.get("order_id") or ""),
        reduce_only=bool(payload.get("reduceOnly") or payload.get("reduce_only") or False),
        post_only=bool(payload.get("postOnly") if payload.get("postOnly") is not None else payload.get("post_only", True)),
        ts=_coerce_dt(payload.get("createdAt") or payload.get("created_at")) or utcnow(),
        updated_at=_coerce_dt(payload.get("updatedAt") or payload.get("updated_at") or payload.get("createdAt")) or utcnow(),
        raw=payload,
    )


def normalize_fill(payload: dict[str, Any] | None) -> Fill | None:
    if not isinstance(payload, dict):
        return None
    symbol = payload.get("market") or payload.get("ticker") or payload.get("symbol")
    if not symbol:
        return None
    size = _coerce_float(payload.get("size") or payload.get("fillSize") or payload.get("quantums"))
    price = _coerce_float(payload.get("price") or payload.get("fillPrice"))
    if size <= 0 or price <= 0:
        return None
    return Fill(
        symbol=str(symbol),
        side=_side_from_any(payload.get("side")),
        size=size,
        price=price,
        fee_usd=_coerce_float(payload.get("fee") or payload.get("feeUsd") or payload.get("fee_usd")),
        client_order_id=str(payload.get("clientId") or payload.get("client_id") or payload.get("clientOrderId") or ""),
        exchange_order_id=str(payload.get("orderId") or payload.get("order_id") or ""),
        fill_id=str(payload.get("id") or payload.get("fillId") or payload.get("fill_id") or ""),
        liquidity=str(payload.get("liquidity") or payload.get("liquidityType") or ""),
        ts=_coerce_dt(payload.get("createdAt") or payload.get("updatedAt") or payload.get("created_at")) or utcnow(),
        raw=payload,
    )


def normalize_trades(symbol: str, payload: dict[str, Any] | None) -> list[TradePrint]:
    if not isinstance(payload, dict):
        return []
    contents = payload.get("contents") or payload
    rows = []
    if isinstance(contents, dict) and isinstance(contents.get("trades"), list):
        rows = contents.get("trades") or []
    elif isinstance(payload.get("trades"), list):
        rows = payload.get("trades") or []
    elif isinstance(payload, dict) and payload.get("price") is not None and payload.get("size") is not None:
        rows = [payload]
    trades: list[TradePrint] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        price = _coerce_float(row.get("price"))
        size = _coerce_float(row.get("size") or row.get("fillSize"))
        if price <= 0 or size <= 0:
            continue
        row_symbol = row.get("market") or row.get("ticker") or row.get("symbol") or payload.get("id") or symbol
        trades.append(
            TradePrint(
                symbol=str(row_symbol),
                price=price,
                size=size,
                side=_side_from_any(row.get("side")),
                ts=_coerce_dt(row.get("createdAt") or row.get("updatedAt") or row.get("created_at")) or utcnow(),
                trade_id=str(row.get("id") or row.get("tradeId") or row.get("trade_id") or ""),
                raw=row,
            )
        )
    return trades


def normalize_funding_payment_effective_at(payload: dict[str, Any] | None) -> datetime | None:
    if not isinstance(payload, dict):
        return None
    rows = payload.get("fundingPayments") or payload.get("funding_payments") or []
    if isinstance(rows, dict):
        rows = list(rows.values())
    if not isinstance(rows, list) or not rows:
        return None
    times = [
        _coerce_dt(item.get("effectiveAt") or item.get("effective_at") or item.get("createdAt"))
        for item in rows
        if isinstance(item, dict)
    ]
    cleaned = [item for item in times if item is not None]
    return max(cleaned) if cleaned else None


def build_fullnode_top_of_book(
    *,
    symbol: str,
    bid_subticks: int | None,
    ask_subticks: int | None,
    bid_quantums: int | None,
    ask_quantums: int | None,
    atomic_resolution: int,
    quantum_conversion_exponent: int,
) -> OrderBookTop | None:
    if bid_subticks is None or ask_subticks is None or bid_quantums is None or ask_quantums is None:
        return None
    bid = subticks_to_price(bid_subticks, atomic_resolution, quantum_conversion_exponent)
    ask = subticks_to_price(ask_subticks, atomic_resolution, quantum_conversion_exponent)
    bid_size = quantums_to_size(bid_quantums, atomic_resolution)
    ask_size = quantums_to_size(ask_quantums, atomic_resolution)
    return OrderBookTop(symbol=symbol, bid=bid, ask=ask, bid_size=bid_size, ask_size=ask_size)


def quantums_to_size(quantums: int, atomic_resolution: int) -> float:
    return quantums / 10 ** (-atomic_resolution)


def subticks_to_price(subticks: int, atomic_resolution: int, quantum_conversion_exponent: int) -> float:
    exponent = atomic_resolution - quantum_conversion_exponent - USDC_ATOMIC_RESOLUTION
    return subticks / 10 ** exponent
