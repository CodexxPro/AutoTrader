from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class BasisCaptureConfig:
    min_net_edge_bps: float = 5.0
    max_basis_age_ms: int = 500


class BasisCaptureStrategy:
    name = "basis_capture"

    def __init__(self, config: BasisCaptureConfig | None = None) -> None:
        self.config = config or BasisCaptureConfig()

    def evaluate(self, perp_mid: float, spot_mid: float) -> float:
        if spot_mid <= 0:
            return 0.0
        return ((perp_mid - spot_mid) / spot_mid) * 10_000
