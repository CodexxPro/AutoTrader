# Hydra-Scalp (dYdX Edition)

Hydra-Scalp is a **demo/simulation-first** scaffold for an event-driven microstructure trading system targeting dYdX v4.

Core stance:

- **LLM is not in the hot path**
- **Paper/replay mode is the default**
- **Risk engine overrides strategy**
- **Exchange integration is abstracted**
- **dYdX indexer read-path and node/full-node write-path are modeled separately**

## What this version now includes

- Async Python package layout
- Event bus
- Risk engine
- Portfolio state with order/position/fill tracking
- Funding-aware execution policy
- Periodic fill/order/position reconciliation loop
- dYdX adapter using the official async SDK shape when installed:
  - indexer market-data websocket
  - subaccount/private stream bridge
  - node-based order placement and cancel flow
  - full-node gRPC/websocket stream integration for L3-style orderbook and subaccount updates
- JSONL market-data recorder
- JSONL replay/backtest harness
- YAML config loader
- Structured logging with stdlib fallback
- SQLite persistence bootstrap
- Tests for risk, parsing, replay, funding policy, and reconciliation

## Safety defaults

- `live_mode: false`
- `max_leverage: 3.0`
- hard stop on daily loss
- startup guard requires `HYDRA_LIVE_ACK=I_UNDERSTAND_THE_RISK` for any live mode launch
- even with credentials present, **paper mode will not broadcast orders**

## Install

Base scaffold only:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .[dev]
```

With the dYdX SDK:

```bash
pip install -e .[dev,dydx]
```

With full-node streaming dependencies:

```bash
pip install -e .[dev,dydx,fullnode]
```

## Supply-chain note

Avoid the compromised `dydx-v4-client==1.1.5.post1` release. This repo pins the optional SDK dependency to `dydx-v4-client>=1.1.6,<2.0.0`.

## Quick start

```bash
cp .env.example .env
cp configs/config.example.yaml configs/local.yaml
python -m apps.trader.main --config configs/local.yaml
```

## Replay a recorded session

Enable the `replay` section in your config, then run:

```bash
python -m apps.backtester.main --config configs/local.yaml
```

## Record live/testnet market data

Set:

```yaml
recording:
  enabled: true
  path: data/dydx-orderbook.jsonl
```

Then start the trader in paper mode.

## Enable reconciliation

```yaml
reconciliation:
  enabled: true
  interval_seconds: 5.0
```

This service uses the indexer account endpoints to compare local orders, positions, fills, and balances with remote state.

## Enable funding-aware filtering

```yaml
funding:
  enabled: true
  max_abs_funding_rate_bps: 8.0
  avoid_before_funding_seconds: 300
  avoid_after_funding_seconds: 45
```

The trader will skip entries when the next funding event is close and the proposed side is likely to **pay** funding.

## Enable full-node streaming

```yaml
full_node_stream:
  enabled: true
  transport: grpc
```

For websocket transport:

```yaml
full_node_stream:
  enabled: true
  transport: websocket
  websocket_url: ${HYDRA_DYDX_FULLNODE_WS}
```

## Repo layout

```text
apps/
  trader/
  backtester/
  reporter/
hydra_scalp/
  adapters/
    dydx/
  core/
  infra/
  strategies/
  supervisor/
configs/
tests/
```

## Remaining gaps

- no SQLAlchemy trade ledger models yet
- full-node fill parsing is best-effort and should be validated against your node version
- no exchange-agnostic arbitrage router yet
- no production deployment manifests yet

That means this is a **usable systems scaffold**, not a finished production bot. Good. Finished bots usually finish your balance too.
