"""PDF-faithful pending-order planning for the Supply & Demand strategy.

This module deliberately contains no ATR/OHLC heuristics and never invents
missing visual judgments. It consumes already-validated visual zone records.
"""
from __future__ import annotations

from typing import Any


def _finite_price(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be numeric")
    result = float(value)
    if not (result == result and abs(result) != float("inf")):
        raise ValueError(f"{field} must be finite")
    return result


def score_pdf_zone(zone: dict[str, Any], opposing_zone: dict[str, Any]) -> dict[str, Any]:
    """Score the six PDF criteria; unknown criteria prevent a final score."""
    required = ("direction", "low", "high", "departure_points",
                "mtf_points", "visit_points", "approach_points",
                "visits", "duration_d1", "duration_h4", "tick_size")
    missing = [key for key in required if key not in zone or zone[key] is None]
    if missing:
        return {"status": "incomplete", "unknown": missing, "score": None}

    direction = zone["direction"]
    if direction not in ("DEMAND", "SUPPLY"):
        raise ValueError("direction must be DEMAND or SUPPLY")
    low = _finite_price(zone["low"], "low")
    high = _finite_price(zone["high"], "high")
    if not low < high:
        raise ValueError("zone low must be below zone high")

    departure = zone["departure_points"]
    mtf = zone["mtf_points"]
    visits = zone["visits"]
    visit_points = zone["visit_points"]
    approach = zone["approach_points"]
    for name, value, allowed in (
        ("departure_points", departure, (0, 1, 2)),
        ("mtf_points", mtf, (0, 1, 2)),
        ("visit_points", visit_points, (0, 1, 2)),
        ("approach_points", approach, (0, 1)),
    ):
        if isinstance(value, bool) or value not in allowed:
            raise ValueError(f"{name} is outside the PDF scoring scale")
    if isinstance(visits, bool) or not isinstance(visits, int) or visits < 0:
        raise ValueError("visits must be a non-negative integer")
    expected_visit_points = 2 if visits <= 1 else (1 if visits == 2 else 0)
    if visit_points != expected_visit_points:
        raise ValueError("visit_points contradict the visit count")

    d1 = zone["duration_d1"]
    h4 = zone["duration_h4"]
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (d1, h4)):
        raise ValueError("duration counts must be non-negative integers")
    d1_class, h4_class = d1 <= 4, h4 <= 4
    if d1_class != h4_class:
        return {"status": "incomplete", "unknown": ["duration_d1_h4_disagree"], "score": None}
    duration_points = 1 if d1_class else 0

    if not isinstance(opposing_zone, dict):
        return {"status": "incomplete", "unknown": ["opposing_zone"], "score": None}
    opposing_direction = "SUPPLY" if direction == "DEMAND" else "DEMAND"
    if opposing_zone.get("direction") != opposing_direction:
        raise ValueError("opposing zone must be in the opposite direction")
    target_edge = ("low" if direction == "DEMAND" else "high")
    target = _finite_price(opposing_zone.get(target_edge), f"opposing_zone.{target_edge}")

    # User-confirmed proximal-edge pending entry; stop is one quote tick
    # beyond the distal edge. No ATR padding or fixed-R target is introduced.
    tick = _finite_price(zone["tick_size"], "tick_size")
    if tick <= 0:
        raise ValueError("tick_size must be positive")
    entry = high if direction == "DEMAND" else low
    stop = low - tick if direction == "DEMAND" else high + tick
    reward = target - entry if direction == "DEMAND" else entry - target
    risk = entry - stop if direction == "DEMAND" else stop - entry
    if reward <= 0 or risk <= 0:
        return {"status": "ineligible", "reason": "target_not_in_profit_direction", "score": None}
    rr = reward / risk
    rr_points = 2 if rr >= 3 else (1 if rr >= 2 else 0)

    score = departure + rr_points + mtf + visit_points + duration_points + approach
    return {
        "status": "eligible" if score >= 9 else "monitor",
        "score": score,
        "criteria": {
            "departure": departure,
            "risk_reward": rr_points,
            "multi_timeframe": mtf,
            "visits": visit_points,
            "duration": duration_points,
            "approach": approach,
        },
        "entry": entry,
        "stop": stop,
        "target": target,
        "risk_reward": rr,
        "order_type": "BUY_LIMIT" if direction == "DEMAND" else "SELL_LIMIT",
        "direction": "BUY" if direction == "DEMAND" else "SELL",
        "entry_rule": "proximal_edge",
        "stop_rule": "beyond_distal_edge_by_one_quote_tick",
        "target_rule": "first_opposing_zone_proximal_edge",
        "unknown": [],
    }
