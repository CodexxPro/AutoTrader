from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer

from hydra_scalp.supervisor.llm_reporter import LlmReporter

app = typer.Typer(add_completion=False)


@app.command()
def main(path: str = typer.Option("data/reports/daily_report.json", "--path")) -> None:
    asyncio.run(_run(path))


async def _run(path: str) -> None:
    reporter = LlmReporter(enabled=False)
    report_path = Path(path)
    if report_path.exists():
        payload = report_path.read_text(encoding="utf-8")
        try:
            data = json.loads(payload)
            summary = json.dumps(data, indent=2)
        except json.JSONDecodeError:
            summary = payload
    else:
        summary = "No trading session data collected yet."
    print(await reporter.summarize("daily-report", summary))


if __name__ == "__main__":
    app()
