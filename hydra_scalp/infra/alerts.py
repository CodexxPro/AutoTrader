from __future__ import annotations

import httpx

from hydra_scalp.infra.logging import get_logger


class AlertSink:
    def __init__(self, webhook_url: str = "", enabled: bool = False) -> None:
        self.webhook_url = webhook_url
        self.enabled = enabled
        self.log = get_logger(__name__)

    async def send(self, text: str) -> None:
        if not self.enabled or not self.webhook_url:
            self.log.info("alert_suppressed", text=text)
            return
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(self.webhook_url, json={"text": text})
