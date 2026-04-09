from __future__ import annotations

import asyncio

import typer

from hydra_scalp.core.bus import EventBus
from hydra_scalp.core.events import Event, EventType
from hydra_scalp.core.recording import ReplayMarketDataStream
from hydra_scalp.infra.config import load_settings
from hydra_scalp.infra.logging import configure_logging, get_logger

app = typer.Typer(add_completion=False)


@app.command()
def main(config: str = typer.Option("configs/config.example.yaml", "--config")) -> None:
    asyncio.run(_run(config))


async def _run(config: str) -> None:
    settings = load_settings(config)
    configure_logging()
    log = get_logger(__name__)
    bus = EventBus()

    async def log_event(event: Event) -> None:
        log.info("replay_event", event_type=event.event_type.value, source=event.source)

    bus.subscribe(EventType.ORDERBOOK, log_event)
    bus.subscribe(EventType.TRADE, log_event)

    if not settings.replay.enabled or not settings.replay.path:
        raise typer.BadParameter("Replay is disabled or replay.path is empty in the config file.")

    await ReplayMarketDataStream(
        bus,
        settings.replay.path,
        speed=settings.replay.speed,
        loop=settings.replay.loop,
    ).stream()


if __name__ == "__main__":
    app()
