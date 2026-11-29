"""Fail-closed orchestration of the PDF visual review and six-criterion scorer.

Every detected zone receives an independent result for all six criteria.
Unknown inputs are listed individually; no final score or trade plan is emitted
until every criterion is verified.
"""
from __future__ import annotations

from typing import Mapping, Sequence

from strategy_fidelity import (
    approach_points,
    count_zone_visits,
    duration_points_by_timeframe,
    matching_lower_timeframes,
    visit_points,
    reward_risk_points,
)
from services.pdf_trade_planner import score_pdf_zone


def _origin_index(bars: Sequence[Mapping], origin_time: str) -> int:
    matches = [i for i, bar in enumerate(bars) if bar.get("time") == origin_time]
    if len(matches) != 1:
        raise ValueError("origin candle must occur exactly once in its timeframe history")
    return matches[0]


def evaluate_pdf_candidate(
    *,
    zone: Mapping,
    visual_review: Mapping,
    timeframe: str,
    bars_by_timeframe: Mapping[str, Sequence[Mapping]],
    candidates_by_timeframe: Mapping[str, Sequence[Mapping]],
    opposing_zone: Mapping | None,
    tick_size: float | None,
) -> dict:
    """Evaluate all six PDF criteria independently; fail closed on unknowns."""
    criteria = {
        "departure": None, "risk_reward": None, "multi_timeframe": None,
        "visits": None, "duration": None, "approach": None,
    }
    reasons = {}

    # Criterion 1: departure strength (visual, independently reviewed).
    departure = visual_review.get("departure")
    if departure != zone.get("departure"):
        reasons["departure"] = "visual_departure_disagreement_or_missing"
    elif departure == "sharp":
        criteria["departure"] = 2
    elif departure == "diagonal":
        criteria["departure"] = 1
    elif departure == "sideways":
        return {"status": "rejected", "reason": "non_directional_departure",
                "score": None, "criteria": criteria,
                "unknown_reasons": {"departure": "sideways_departure_rejected"}}
    else:
        reasons["departure"] = "departure_visual_unresolved"

    # Criterion 6: approach to the zone (not the departure).
    try:
        criteria["approach"] = approach_points(visual_review.get("approach"))
    except (TypeError, ValueError):
        criteria["approach"] = None
    if criteria["approach"] is None:
        reasons["approach"] = "approach_visual_unresolved"

    # Criterion 4: return visits on the zone's own timeframe.
    timeframe_bars = bars_by_timeframe.get(timeframe, ())
    if not timeframe_bars:
        reasons["visits"] = "candidate_timeframe_history_missing"
    else:
        try:
            origin_idx = _origin_index(timeframe_bars, zone["origin_start"])
            visits = count_zone_visits(
                timeframe_bars, float(zone["low"]), float(zone["high"]), origin_idx
            )
            criteria["visits"] = visit_points(visits)
        except (KeyError, TypeError, ValueError) as exc:
            reasons["visits"] = f"visit_count_unresolved: {exc}"

    # Criterion 5: D1 and H4 duration; preserve both counts and disagreement.
    d1_bars = bars_by_timeframe.get("D1", ())
    h4_bars = bars_by_timeframe.get("H4", ())
    if not d1_bars or not h4_bars:
        duration = {"score": None, "d1_count": None, "h4_count": None}
        reasons["duration"] = "D1_or_H4_history_missing"
    else:
        origin_time = str(zone.get("origin_start", ""))
        d1_after = [b for b in d1_bars if str(b.get("time", "")) > origin_time]
        h4_after = [b for b in h4_bars if str(b.get("time", "")) > origin_time]
        duration = duration_points_by_timeframe(
            d1_after, h4_after, float(zone["low"]), float(zone["high"])
        )
        criteria["duration"] = duration["score"]
        if duration["score"] is None:
            if not d1_after or not h4_after:
                reasons["duration"] = "insufficient_closed_D1_or_H4_bars_after_zone"
            else:
                reasons["duration"] = "D1_H4_touch_counts_disagree"

    # Criterion 3: same-direction, overlapping zones on lower timeframes.
    try:
        mtf = matching_lower_timeframes(
            timeframe, zone, candidates_by_timeframe
        )
        criteria["multi_timeframe"] = mtf["points"]
        if not mtf["eligible"]:
            reasons["multi_timeframe"] = mtf["rejection_reason"]
    except (KeyError, TypeError, ValueError) as exc:
        mtf = {"eligible": False, "points": None, "rejection_reason": str(exc)}
        reasons["multi_timeframe"] = f"mtf_evaluation_error: {exc}"

    # Criterion 2: calculate R:R independently so other unknown criteria do not hide it.
    if not opposing_zone:
        reasons["risk_reward"] = "prior_opposing_destination_missing"
    elif tick_size is None:
        reasons["risk_reward"] = "verified_instrument_tick_size_missing"
    else:
        try:
            direction = zone.get("direction")
            low, high = float(zone["low"]), float(zone["high"])
            tick = float(tick_size)
            if tick <= 0:
                raise ValueError("tick_size must be positive")
            entry = high if direction == "DEMAND" else low
            stop = low - tick if direction == "DEMAND" else high + tick
            target_edge = "low" if direction == "DEMAND" else "high"
            target = float(opposing_zone[target_edge])
            _ratio, criteria["risk_reward"] = reward_risk_points(
                entry, stop, target, direction
            )
        except (KeyError, TypeError, ValueError) as exc:
            reasons["risk_reward"] = f"risk_reward_calculation_error: {exc}"

    # Return all criterion outcomes, even when several are unknown.
    if reasons:
        return {
            "status": "incomplete", "score": None, "criteria": criteria,
            "reason": next(iter(reasons.values())), "unknown_reasons": reasons,
            "visits_count": visits if "visits" in locals() else None,
            "duration": duration, "mtf": mtf,
            "target_origin": opposing_zone.get("origin_start") if opposing_zone else None,
        }

    # Re-run the planner only after all six criterion inputs are known.
    plan_input = {
        "direction": zone["direction"], "low": zone["low"], "high": zone["high"],
        "departure_points": criteria["departure"],
        "mtf_points": criteria["multi_timeframe"],
        "visit_points": criteria["visits"],
        "approach_points": criteria["approach"],
        "visits": visits,
        "duration_d1": duration["d1_count"],
        "duration_h4": duration["h4_count"],
        "tick_size": tick_size,
    }
    plan = score_pdf_zone(plan_input, opposing_zone)
    return {
        **plan, "timeframe": timeframe,
        "zone": {"low": zone["low"], "high": zone["high"],
                 "direction": zone["direction"], "origin_start": zone["origin_start"]},
        "visual_review": dict(visual_review), "mtf": mtf,
        "visits_count": visits, "duration": duration,
        "criteria_source": "PDF six-criterion rubric",
        "unknown_reasons": {},
    }
