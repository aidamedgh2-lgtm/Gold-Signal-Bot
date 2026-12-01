"""Fail-closed orchestration of the PDF visual review and six-criterion scorer.

This is the integration boundary between visual observations and deterministic
strategy calculations. It never sends alerts or executes broker orders.
"""
from __future__ import annotations

from typing import Mapping, Sequence

from strategy_fidelity import (
    approach_points,
    count_zone_visits,
    duration_points_by_timeframe,
    matching_lower_timeframes,
    visit_points,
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
    """Evaluate one AI-agreed visual zone using the six original PDF criteria.

    Any missing/ambiguous input blocks the final score and trade plan.
    """
    if visual_review.get("zone_readability") != "clear":
        return {"status": "incomplete", "reason": "zone_not_visually_clear", "score": None}
    if visual_review.get("departure") != zone.get("departure"):
        return {"status": "incomplete", "reason": "visual_departure_disagreement", "score": None}
    if visual_review.get("departure") in ("sideways", "uncertain"):
        return {"status": "rejected", "reason": "non_directional_departure", "score": None}
    if visual_review.get("approach") not in ("fast", "diagonal", "sideways"):
        return {"status": "incomplete", "reason": "approach_unresolved", "score": None}
    if not opposing_zone:
        return {"status": "incomplete", "reason": "prior_opposing_destination_missing", "score": None}

    required_tfs = ("D1", "H4", timeframe)
    if any(tf not in bars_by_timeframe or not bars_by_timeframe[tf] for tf in required_tfs):
        return {"status": "incomplete", "reason": "required_timeframe_history_missing", "score": None}
    if timeframe not in bars_by_timeframe:
        return {"status": "incomplete", "reason": "candidate_timeframe_history_missing", "score": None}

    try:
        origin_idx = _origin_index(bars_by_timeframe[timeframe], zone["origin_start"])
        visits = count_zone_visits(
            bars_by_timeframe[timeframe], float(zone["low"]), float(zone["high"]), origin_idx
        )
        origin_time = zone["origin_start"]
        # Only bars after the zone-origin candle are counted; all supplied bars
        # are closed candles at the evaluation checkpoint.
        d1_after = [b for b in bars_by_timeframe["D1"] if b.get("time", "") > origin_time]
        h4_after = [b for b in bars_by_timeframe["H4"] if b.get("time", "") > origin_time]
        duration = duration_points_by_timeframe(
            d1_after, h4_after, float(zone["low"]), float(zone["high"])
        )
        mtf = matching_lower_timeframes(
            timeframe, zone, candidates_by_timeframe
        )
        # A diagonal parent zone is provisional and must be confirmed by
        # a sharp, same-direction overlapping lower-timeframe zone. A sharp
        # parent with no lower-timeframe match is still scoreable: criterion 3
        # simply receives zero points rather than making the whole score unknown.
        if zone.get("departure") == "diagonal" and not mtf["eligible"]:
            return {
                "status": "incomplete",
                "reason": mtf["rejection_reason"],
                "score": None,
                "visits": visits,
                "duration": duration,
            }
        visit_score = visit_points(visits)
        plan_input = {
            "direction": zone["direction"],
            "low": zone["low"],
            "high": zone["high"],
            "departure_points": 2 if visual_review["departure"] == "sharp" else 1,
            "mtf_points": mtf["points"],
            "visit_points": visit_score,
            "approach_points": approach_points(visual_review["approach"]),
            "visits": visits,
            "duration_d1": duration["d1_count"],
            "duration_h4": duration["h4_count"],
            "planned_entry": zone.get("planned_entry"),
            "planned_stop": zone.get("planned_stop"),
        }
        if duration["score"] is None:
            return {
                "status": "incomplete",
                "reason": "d1_h4_duration_disagreement_or_missing_bars",
                "score": None,
                "visits": visits,
                "duration": duration,
                "mtf": mtf,
            }
        plan = score_pdf_zone(plan_input, opposing_zone)
        return {
            **plan,
            "timeframe": timeframe,
            "zone": {"low": zone["low"], "high": zone["high"],
                     "direction": zone["direction"], "origin_start": zone["origin_start"]},
            "visual_review": dict(visual_review),
            "mtf": mtf,
            "visits": visits,
            "duration": duration,
            "criteria_source": "PDF six-criterion rubric",
        }
    except (KeyError, TypeError, ValueError) as exc:
        return {"status": "incomplete", "reason": f"invalid_or_missing_input: {exc}", "score": None}