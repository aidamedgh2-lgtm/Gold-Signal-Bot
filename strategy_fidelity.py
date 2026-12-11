"""Literal scoring primitives for the original Supply & Demand PDF."""
from __future__ import annotations
from math import isfinite
from datetime import datetime, timedelta, timezone
from typing import Iterable, Mapping, Sequence

VALID_TIMEFRAMES = ("MN1", "W1", "D1", "H4", "H1", "M15")
TIMEFRAME_ORDER = {tf: index for index, tf in enumerate(VALID_TIMEFRAMES)}


def timeframe_candle_close(time_value: str, timeframe: str) -> str:
    """Return the close boundary for a candle whose timestamp marks its open."""
    stamp = datetime.fromisoformat(str(time_value).replace("Z", "+00:00"))
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    if timeframe == "MN1":
        if stamp.month == 12:
            closed = stamp.replace(year=stamp.year + 1, month=1, day=1)
        else:
            closed = stamp.replace(month=stamp.month + 1, day=1)
    else:
        durations = {
            "W1": timedelta(days=7), "D1": timedelta(days=1),
            "H4": timedelta(hours=4), "H1": timedelta(hours=1),
            "M15": timedelta(minutes=15),
        }
        if timeframe not in durations:
            raise ValueError(f"unknown timeframe: {timeframe}")
        closed = stamp + durations[timeframe]
    return closed.isoformat(sep=" ")


def _finite_number(value: float, name: str) -> float:
    number = float(value)
    if not isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


def departure_strength_points(visual_classification: str | None) -> int | None:
    mapping = {"sideways": 0, "diagonal": 1, "sharp": 2, "near_vertical": 2}
    if visual_classification in (None, "uncertain"):
        return None
    if visual_classification not in mapping:
        raise ValueError("unknown departure visual classification")
    return mapping[visual_classification]


def approach_points(visual_classification: str | None) -> int | None:
    mapping = {"fast": 1, "diagonal": 0, "sideways": 0}
    if visual_classification in (None, "uncertain"):
        return None
    if visual_classification not in mapping:
        raise ValueError("unknown approach visual classification")
    return mapping[visual_classification]


def reward_risk_points(entry: float, stop: float, target: float, direction: str) -> tuple[float, int]:
    """Use explicit planned entry, beyond-zone stop and prior opposing destination."""
    entry, stop, target = (_finite_number(entry, "entry"), _finite_number(stop, "stop"),
                           _finite_number(target, "target"))
    if direction not in ("DEMAND", "SUPPLY"):
        raise ValueError("direction must be DEMAND or SUPPLY")
    risk = entry - stop if direction == "DEMAND" else stop - entry
    reward = target - entry if direction == "DEMAND" else entry - target
    if risk <= 0 or reward < 0:
        raise ValueError("stop/target are on the wrong side of entry")
    ratio = reward / risk
    return ratio, (2 if ratio >= 3 else (1 if ratio >= 2 else 0))


def hierarchical_mtf_points(aligned_timeframes: Iterable[str]) -> int:
    """3+ hierarchically ordered frames=2; 2 ordered frames=1; otherwise 0."""
    aligned = set(aligned_timeframes)
    unknown = aligned.difference(VALID_TIMEFRAMES)
    if unknown:
        raise ValueError(f"unknown timeframe(s): {sorted(unknown)}")
    # The PDF requires a top-down hierarchy, but examples allow skipping a
    # timeframe when no suitable zone exists on it (e.g. MN1 then D1).
    ordered = sorted(aligned, key=TIMEFRAME_ORDER.__getitem__)
    if len(ordered) >= 3:
        return 2
    if len(ordered) == 2:
        return 1
    return 0


def _positive_range(value, name):
    if value is None:
        return None
    number = _finite_number(value, name)
    if number <= 0:
        raise ValueError(f"{name} must be positive")
    return number


def zone_tolerance(range_a: float, range_b: float, alpha: float,
                   method: str = "mean") -> float:
    """Return a symmetric gap allowance from the two zones' final base candles.

    The range is High-Low of the last candle in the visually identified base,
    immediately before the departure. Alpha is a calibration parameter, not a
    PDF-defined constant. 'min' is conservative; 'mean' is less restrictive.
    """
    a = _positive_range(range_a, "reference range A")
    b = _positive_range(range_b, "reference range B")
    factor = _finite_number(alpha, "tolerance alpha")
    if not 0 <= factor <= 1:
        raise ValueError("tolerance alpha must be between 0 and 1")
    if method == "min":
        scale = min(a, b)
    elif method == "mean":
        scale = (a + b) / 2.0
    else:
        raise ValueError("tolerance method must be 'min' or 'mean'")
    return factor * scale


def diagnose_mtf_candidate_pairs(parent_tf: str, parent_zone: Mapping,
                                 candidates_by_tf: Mapping[str, Sequence[Mapping]]) -> list[dict]:
    """Explain every candidate pair; this diagnostic never alters MTF scoring."""
    rows = []
    for tf, candidates in candidates_by_tf.items():
        for index, candidate in enumerate(candidates):
            reason = "eligible_for_price_overlap_test"
            if tf not in TIMEFRAME_ORDER:
                reason = "unknown_timeframe"
            elif tf == parent_tf:
                reason = "same_timeframe_as_parent"
            elif candidate.get("direction") != parent_zone.get("direction"):
                reason = "direction_mismatch"
            elif candidate.get("status") not in (None, "VISUAL_REVIEW_AGREED",
                    "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED",
                    "GEMINI_SINGLE_PROVIDER_ACCEPTED", "SINGLE_MODEL_HISTORICAL_ACCEPTED"):
                reason = "candidate_status_not_accepted"
            elif candidate.get("departure", candidate.get("detector_departure")) not in (
                    "sharp", "diagonal", None):
                reason = "candidate_departure_not_directional"
            elif float(candidate["low"]) >= float(candidate["high"]):
                reason = "invalid_candidate_price_range"
            elif max(float(parent_zone["low"]), float(candidate["low"])) > min(
                    float(parent_zone["high"]), float(candidate["high"])):
                reason = "no_common_price_overlap"
            rows.append({"parent_timeframe": parent_tf, "candidate_timeframe": tf,
                         "candidate_index": index, "candidate_case_id": candidate.get("case_id"),
                         "decision": reason})
    return rows


def matching_lower_timeframes(parent_tf: str, parent_zone: Mapping,
                              candidates_by_tf: Mapping[str, Sequence[Mapping]],
                              tolerance: float | None = None,
                              tolerance_alpha: float = 0.0,
                              tolerance_method: str = "mean") -> dict:
    """Find the largest common-price cluster across distinct timeframes.

    AI-reviewed zones are compared only with the same supply/demand direction.
    When tolerance_alpha > 0, each candidate cluster gets a pair-range-based
    allowance derived from the High-Low range of each timeframe's final base
    candle. A single common price must remain after the allowance; chained
    pairwise overlaps do not count. The default alpha remains zero until
    historical calibration establishes a defensible setting.
    """
    if parent_tf not in TIMEFRAME_ORDER:
        raise ValueError(f"unknown parent timeframe: {parent_tf}")
    low = _finite_number(parent_zone["low"], "zone low")
    high = _finite_number(parent_zone["high"], "zone high")
    direction = parent_zone.get("direction")
    departure = parent_zone.get("departure", parent_zone.get("detector_departure"))
    alpha = _finite_number(tolerance_alpha, "tolerance alpha")
    if not 0 <= alpha <= 1:
        raise ValueError("tolerance alpha must be between 0 and 1")
    fixed_tolerance = None if tolerance is None else _finite_number(tolerance, "tolerance")
    if fixed_tolerance is not None and fixed_tolerance < 0:
        raise ValueError("tolerance cannot be negative")
    if tolerance_method not in ("min", "mean"):
        raise ValueError("tolerance method must be 'min' or 'mean'")
    if direction not in ("DEMAND", "SUPPLY") or low >= high:
        raise ValueError("invalid parent zone")
    if departure not in ("sharp", "diagonal", "sideways", "uncertain"):
        raise ValueError("parent departure classification missing or invalid")
    if departure in ("sideways", "uncertain"):
        return {
            "eligible": False, "rejection_reason": "parent_departure_not_directional",
            "aligned_timeframes": [], "matched_lower_timeframes": [],
            "matched_timeframes": [], "points": 0, "common_price_range": None,
            "tolerance": 0.0, "tolerance_method": tolerance_method,
        }

    parent_range = _positive_range(parent_zone.get("reference_candle_range"),
                                   "parent reference candle range")
    groups = {}
    for tf, rows in candidates_by_tf.items():
        if tf not in TIMEFRAME_ORDER or tf == parent_tf:
            continue
        accepted = []
        for candidate in rows:
            if candidate.get("direction") != direction:
                continue
            if candidate.get("status") not in (None, "VISUAL_REVIEW_AGREED", "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED", "GEMINI_SINGLE_PROVIDER_ACCEPTED", "SINGLE_MODEL_HISTORICAL_ACCEPTED"):
                continue
            candidate_departure = candidate.get("departure", candidate.get("detector_departure"))
            if candidate_departure not in ("sharp", "diagonal"):
                continue
            c_low = _finite_number(candidate["low"], "candidate low")
            c_high = _finite_number(candidate["high"], "candidate high")
            if c_low >= c_high:
                continue
            c_range = _positive_range(candidate.get("reference_candle_range"),
                                      "candidate reference candle range")
            accepted.append((c_low, c_high, c_range, candidate_departure))
        if accepted:
            groups[tf] = accepted

    ordered_tfs = sorted(groups, key=TIMEFRAME_ORDER.__getitem__)
    best_frames = [parent_tf]
    best_range = [low, high]
    best_tolerance = 0.0
    selected = []

    def evaluate_selection():
        nonlocal best_frames, best_range, best_tolerance
        if not selected:
            return
        if departure == "diagonal" and not any(
            TIMEFRAME_ORDER[item[0]] > TIMEFRAME_ORDER[parent_tf] and item[4] == "sharp"
            for item in selected
        ):
            return
        ranges = [parent_range] + [item[3] for item in selected]
        if fixed_tolerance is not None:
            allowance = fixed_tolerance
        elif alpha > 0 and all(value is not None for value in ranges):
            if tolerance_method == "min":
                scale = min(ranges)
            else:
                scale = sum(ranges) / len(ranges)
            allowance = alpha * scale
        else:
            # Missing reference-candle evidence never creates a guessed margin.
            allowance = 0.0
        half = allowance / 2.0
        left = max([low - half] + [item[1] - half for item in selected])
        right = min([high + half] + [item[2] + half for item in selected])
        if left > right:
            return
        frames = [parent_tf] + [item[0] for item in selected]
        frames.sort(key=TIMEFRAME_ORDER.__getitem__)
        width = right - left
        best_width = best_range[1] - best_range[0]
        if len(frames) > len(best_frames) or (
            len(frames) == len(best_frames) and width > best_width
        ):
            best_frames = frames
            best_range = [left, right]
            best_tolerance = allowance

    def search(index):
        if index >= len(ordered_tfs):
            evaluate_selection()
            return
        # A timeframe with no selected zone is allowed to be skipped.
        search(index + 1)
        tf = ordered_tfs[index]
        for c_low, c_high, c_range, candidate_departure in groups[tf]:
            selected.append((tf, c_low, c_high, c_range, candidate_departure))
            search(index + 1)
            selected.pop()

    search(0)
    points = 2 if len(best_frames) >= 3 else 1 if len(best_frames) == 2 else 0
    diagonal_confirmed = (
        departure != "diagonal"
        or any(TIMEFRAME_ORDER[tf] > TIMEFRAME_ORDER[parent_tf] for tf in best_frames)
    )
    return {
        "eligible": diagonal_confirmed,
        "rejection_reason": "" if diagonal_confirmed else "diagonal_parent_requires_sharp_lower_confirmation",
        "aligned_timeframes": best_frames,
        "matched_lower_timeframes": [tf for tf in best_frames if TIMEFRAME_ORDER[tf] > TIMEFRAME_ORDER[parent_tf]],
        "matched_timeframes": best_frames,
        "points": points,
        "common_price_range": best_range,
        "tolerance": best_tolerance,
        "tolerance_method": "fixed" if fixed_tolerance is not None else tolerance_method,
        "tolerance_alpha": alpha,
    }


def compare_mtf_tolerance_variants(parent_tf: str, parent_zone: Mapping,
                                   candidates_by_tf: Mapping[str, Sequence[Mapping]],
                                   alphas=(0.05, 0.10, 0.15),
                                   methods=("min", "mean")) -> list[dict]:
    """Diagnostic sweep; never changes the production/default tolerance."""
    results = []
    for method in methods:
        for alpha in alphas:
            result = matching_lower_timeframes(
                parent_tf, parent_zone, candidates_by_tf,
                tolerance_alpha=alpha, tolerance_method=method,
            )
            results.append({
                "method": method, "alpha": float(alpha),
                "points": result["points"],
                "eligible": result["eligible"],
                "rejection_reason": result["rejection_reason"],
                "aligned_timeframes": result["aligned_timeframes"],
                "common_price_range": result["common_price_range"],
                "tolerance": result["tolerance"],
            })
    return results

def _touches(bar: Mapping[str, float], zone_low: float, zone_high: float) -> bool:
    return float(bar["low"]) <= zone_high and float(bar["high"]) >= zone_low


def trace_zone_visits(bars: Sequence[Mapping[str, float]], zone_low: float,
                      zone_high: float, origin_end_index: int) -> dict:
    """Count returns only after a post-base candle proves price left the zone.

    The origin candle is the final base candle, not evidence of departure.
    Any overlapping candles after the base belong to the initial departure
    until the first fully non-overlapping candle closes. Only a later touch
    can start the first return visit.
    """
    if zone_low >= zone_high:
        raise ValueError("zone_low must be below zone_high")
    if origin_end_index < -1 or origin_end_index >= len(bars):
        raise ValueError("origin_end_index out of range")
    visits, clusters, current = [], [], []
    departure_complete = False
    in_visit = False
    for index in range(origin_end_index + 1, len(bars)):
        bar = bars[index]
        touching = _touches(bar, zone_low, zone_high)
        stamp = str(bar.get("time", index))
        if not departure_complete:
            if not touching:
                departure_complete = True
            in_visit = False
            continue
        if touching:
            if not in_visit:
                visits.append({"index": index, "time": stamp})
            current.append({"index": index, "time": stamp})
        elif current:
            clusters.append(current)
            current = []
        in_visit = touching
    if current:
        clusters.append(current)
    return {
        "visit_count": len(visits), "visits": visits,
        "merged_touch_clusters": clusters,
        "departure_confirmed": departure_complete,
    }


def count_zone_visits(bars: Sequence[Mapping[str, float]], zone_low: float,
                      zone_high: float, origin_end_index: int) -> int:
    """Count distinct returns after post-base departure is evidenced."""
    return trace_zone_visits(bars, zone_low, zone_high, origin_end_index)["visit_count"]


def visit_points(visits: int) -> int:
    """Fresh/unvisited or first return=2; second=1; third+=0."""
    if visits < 0:
        raise ValueError("visits cannot be negative")
    return 2 if visits <= 1 else (1 if visits == 2 else 0)


def duration_points(bars: Sequence[Mapping[str, float]], zone_low: float,
                    zone_high: float) -> tuple[int, int]:
    """Count touching bars on one timeframe: <=4=1, >=5=0."""
    if zone_low >= zone_high:
        raise ValueError("zone_low must be below zone_high")
    count = sum(1 for bar in bars if _touches(bar, zone_low, zone_high))
    return (1 if count <= 4 else 0), count


def duration_points_by_timeframe(d1_bars: Sequence[Mapping[str, float]],
                                 h4_bars: Sequence[Mapping[str, float]],
                                 zone_low: float, zone_high: float) -> dict:
    """Return a score only when D1 and H4 agree; expose both counts."""
    if not d1_bars or not h4_bars:
        return {"score": None, "d1_count": None, "h4_count": None, "scores_agree": None}
    d1_score, d1_count = duration_points(d1_bars, zone_low, zone_high)
    h4_score, h4_count = duration_points(h4_bars, zone_low, zone_high)
    # The PDF awards points by the <=4 / >=5 threshold. If D1 and H4
    # produce the same point value, the criterion is resolved even when
    # their raw candle counts differ; only conflicting point values are unknown.
    scores_agree = d1_score == h4_score
    return {"score": d1_score if scores_agree else None,
            "d1_count": d1_count, "h4_count": h4_count,
            "scores_agree": scores_agree}


def score_six_criteria(*, departure_visual: str | None, approach_visual: str | None,
                       rr_points: int | None, mtf_points: int | None,
                       visits: int | None, duration_points_value: int | None) -> dict:
    """Return a total only when every criterion has a verified value."""
    if rr_points is not None and rr_points not in (0, 1, 2):
        raise ValueError("invalid RR points")
    if mtf_points is not None and mtf_points not in (0, 1, 2):
        raise ValueError("invalid MTF points")
    if duration_points_value is not None and duration_points_value not in (0, 1):
        raise ValueError("invalid duration points")
    parts = {
        "departure": departure_strength_points(departure_visual),
        "rr": rr_points, "mtf": mtf_points,
        "visits": visit_points(visits) if visits is not None else None,
        "duration": duration_points_value,
        "approach": approach_points(approach_visual),
    }
    complete = all(value is not None for value in parts.values())
    return {"criteria": parts, "complete": complete,
            "total": sum(parts.values()) if complete else None}


def decision_for_score(total: int | None) -> str:
    """PDF: 9-10 pending-order candidate; 7-8 monitor; <=6 reject."""
    if total is None:
        return "incomplete"
    if total < 0 or total > 10:
        raise ValueError("total must be between 0 and 10")
    if total >= 9:
        return "pending_candidate"
    if total >= 7:
        return "monitor"
    return "reject"
