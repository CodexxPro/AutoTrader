from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class TriangularArbConfig:
    min_post_fee_edge_bps: float = 7.0


class TriangularArbStrategy:
    name = "triangular_arb"

    def __init__(self, config: TriangularArbConfig | None = None) -> None:
        self.config = config or TriangularArbConfig()

    def edge_bps(self, implied_cross: float, observed_cross: float) -> float:
        if observed_cross <= 0:
            return 0.0
        return ((implied_cross - observed_cross) / observed_cross) * 10_000
