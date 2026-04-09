from __future__ import annotations

from hydra_scalp.infra.logging import get_logger


class LlmReporter:
    """Supervisor/reporting seam only. Not for hot-path trading decisions."""

    def __init__(self, enabled: bool = False, model: str = "gpt-5.4") -> None:
        self.enabled = enabled
        self.model = model
        self.log = get_logger(__name__)

    async def summarize(self, title: str, content: str) -> str:
        if not self.enabled:
            return "LLM reporter disabled."
        self.log.info("llm_summary_requested", title=title, model=self.model)
        return f"[stub summary by {self.model}] {title}: {content[:300]}"
