from __future__ import annotations

from dataclasses import dataclass

BULLISH = "Bullish demand / tighter supply"
BASE = "Normal market conditions"
WEAK = "Weak demand / oversupply"
FX_HIGH = "Higher USD/INR"
FX_BASE = "Base USD/INR"
FX_LOW = "Lower USD/INR"


@dataclass(frozen=True)
class ScenarioPoint:
    base: float
    high: float
    low: float
    scenario_spread_pct: float


def make_scenarios(base_forecast: float, spread_pct: float) -> ScenarioPoint:
    """Create symmetric stress paths using the historical absolute endpoint error envelope.

    These are statistical stress paths, not causal supply/demand forecasts and not
    guaranteed prediction intervals.
    """
    spread = max(0.0, float(spread_pct) / 100.0)
    return ScenarioPoint(
        base=float(base_forecast),
        high=float(base_forecast * (1.0 + spread)),
        low=float(max(0.0, base_forecast * (1.0 - spread))),
        scenario_spread_pct=spread * 100.0,
    )


def labels_for(series_type: str) -> tuple[str, str, str]:
    if series_type == "FX":
        return FX_HIGH, FX_BASE, FX_LOW
    return BULLISH, BASE, WEAK
