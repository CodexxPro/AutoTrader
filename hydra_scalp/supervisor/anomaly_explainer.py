from __future__ import annotations


def explain_pause(reason: str, metric_value: float | int | None = None) -> str:
    if metric_value is None:
        return f"Trading paused: {reason}."
    return f"Trading paused: {reason}. metric={metric_value}"
