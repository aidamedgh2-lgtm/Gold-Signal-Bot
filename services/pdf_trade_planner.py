"""Deterministic PDF zone scoring and staged target planning."""
from __future__ import annotations
from typing import Any


def _finite_price(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be numeric")
    result = float(value)
    if not (result == result and abs(result) != float("inf")):
        raise ValueError(f"{field} must be finite")
    return result


def _target_prices(opposing_zone: dict[str, Any], direction: str, entry: float) -> list[float]:
    """Return price-ordered, historically evidenced opposing-zone targets.

    target_levels is an optional ordered list of opposing-zone dictionaries
    (or numeric target prices) extracted from the original impulse path.
    The final level is the original destination reached by that impulse.
    """
    raw = opposing_zone.get("target_levels")
    if raw is None:
        raw = [opposing_zone]
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ValueError("target_levels must be a non-empty sequence")
    prices = []
    for index, level in enumerate(raw):
        if isinstance(level, dict):
            expected = "SUPPLY" if direction == "DEMAND" else "DEMAND"
            if level.get("direction", expected) != expected:
                raise ValueError("target level direction invalid")
            key = "low" if direction == "DEMAND" else "high"
            price = _finite_price(level.get(key), f"target_levels[{index}].{key}")
        else:
            price = _finite_price(level, f"target_levels[{index}]")
        if (direction == "DEMAND" and price <= entry) or (direction == "SUPPLY" and price >= entry):
            continue
        prices.append(price)
    # Deduplicate and order in the trade direction. Do not invent missing levels.
    prices = sorted(set(prices), reverse=(direction == "SUPPLY"))
    if not prices:
        raise ValueError("no valid target levels beyond entry")
    return prices


def score_pdf_zone(zone: dict[str, Any], opposing_zone: dict[str, Any] | None) -> dict[str, Any]:
    required = ("direction", "low", "high", "departure_points", "mtf_points",
                "visit_points", "approach_points", "visits", "duration_d1",
                "duration_h4", "planned_entry", "planned_stop")
    missing = [
        key for key in required
        if key not in zone or (zone[key] is None and key != "approach_points")
    ]
    if missing:
        return {"status": "incomplete", "unknown": missing, "score": None}
    direction = zone["direction"]
    if direction not in ("DEMAND", "SUPPLY"):
        raise ValueError("direction must be DEMAND or SUPPLY")
    low, high = _finite_price(zone["low"], "low"), _finite_price(zone["high"], "high")
    entry = _finite_price(zone["planned_entry"], "planned_entry")
    stop = _finite_price(zone["planned_stop"], "planned_stop")
    if not low < high:
        raise ValueError("zone low must be below zone high")
    if direction == "DEMAND" and stop >= low:
        raise ValueError("demand stop must be below zone")
    if direction == "SUPPLY" and stop <= high:
        raise ValueError("supply stop must be above zone")
    departure, mtf = zone["departure_points"], zone["mtf_points"]
    visits, vp, approach = zone["visits"], zone["visit_points"], zone["approach_points"]
    for name, value, allowed in (
        ("departure_points", departure, (0, 1, 2)),
        ("mtf_points", mtf, (0, 1, 2)),
        ("visit_points", vp, (0, 1, 2)),
        ("approach_points", approach, (0, 1)),
    ):
        if name == "approach_points" and value is None:
            continue
        if isinstance(value, bool) or value not in allowed:
            raise ValueError(f"{name} outside PDF scoring scale")
    if isinstance(visits, bool) or not isinstance(visits, int) or visits < 0:
        raise ValueError("visits must be non-negative integer")
    if vp != (2 if visits <= 1 else 1 if visits == 2 else 0):
        raise ValueError("visit_points contradict visit count")
    d1, h4 = zone["duration_d1"], zone["duration_h4"]
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (d1, h4)):
        raise ValueError("duration counts must be non-negative integers")
    if (d1 <= 4) != (h4 <= 4):
        return {"status": "incomplete", "unknown": ["duration_d1_h4_disagree"], "score": None}
    duration_points = 1 if d1 <= 4 else 0
    if not isinstance(opposing_zone, dict):
        return {"status": "incomplete", "unknown": ["opposing_zone"], "score": None}
    try:
        targets = _target_prices(opposing_zone, direction, entry)
    except (TypeError, ValueError) as exc:
        return {"status": "incomplete", "reason": f"target_ladder_unresolved: {exc}", "score": None}
    target = targets[-1]
    risk = entry - stop if direction == "DEMAND" else stop - entry
    reward = target - entry if direction == "DEMAND" else entry - target
    if risk <= 0 or reward <= 0:
        return {"status": "ineligible", "reason": "entry_stop_or_target_wrong_side", "score": None}
    rr = reward / risk
    if rr < 2:
        return {"status": "reject", "reason": "risk_reward_below_minimum_1_2",
                "risk_reward": rr, "entry": entry, "stop": stop, "target": target, "score": None}
    rr_points = 2 if rr >= 3 else 1
    known_score = departure + rr_points + mtf + vp + duration_points
    criteria = {
        "departure": departure, "risk_reward": rr_points, "multi_timeframe": mtf,
        "visits": vp, "duration": duration_points, "approach": approach,
    }
    if approach is None:
        return {
            "status": "incomplete",
            "reason": "approach_unresolved",
            "score": None,
            "partial_score": known_score,
            "criteria": criteria,
            "entry": entry, "stop": stop, "target": target,
            "risk_reward": rr, "risk_reward_points": rr_points,
            "target_levels": targets,
            "unknown": ["approach"],
        }
    score = known_score + approach
    return {
        "status": "eligible" if score >= 9 else "monitor" if score >= 7 else "reject",
        "score": score,
        "criteria": criteria,
        "entry": entry, "stop": stop, "target": target, "risk_reward": rr,
        "target_levels": targets,
        "target_management": {
            "method": "staged_targets_from_evidenced_opposing_zones",
            "target_1": targets[0],
            "target_2": targets[1] if len(targets) > 1 else None,
            "target_3": targets[2] if len(targets) > 2 else None,
            "move_stop_to_entry_after_target_1": True,
            "staged_execution_simulator_required": True,
            "final_target_is_prior_impulse_destination": True,
        },
        "order_type": "MARKET_BUY" if direction == "DEMAND" else "MARKET_SELL",
        "direction": "BUY" if direction == "DEMAND" else "SELL",
        "target_rule": "prior_impulse_opposing_destination_with_staged_levels",
        "unknown": [],
    }
