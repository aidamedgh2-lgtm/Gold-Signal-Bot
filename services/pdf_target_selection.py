"""Shared, causal selection of the first opposing zone reached in the source impulse."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Mapping, Sequence

from strategy_fidelity import timeframe_candle_close


def _utc(value: str) -> datetime:
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def _touches(bar: Mapping, zone: Mapping) -> bool:
    return float(bar["low"]) <= float(zone["high"]) and float(bar["high"]) >= float(zone["low"])


def choose_prior_opposing_destination(
    zone: Mapping,
    candidates: Sequence[Mapping],
    bars_by_timeframe: Mapping[str, Sequence[Mapping]],
    *,
    checkpoint_time: str | None = None,
    allow_single_model: bool = False,
    diagnostics: list[dict] | None = None,
) -> Mapping | None:
    """Return only the first opposing zone touched after source departure and before its first return.

    This is the sole target-selection implementation for live planning and replay.
    Standard mode accepts VISUAL_REVIEW_AGREED only. The two explicit
    single-model statuses are accepted only when allow_single_model=True.
    Distinct targets touched in the same OHLC candle are rejected as ambiguous;
    no target ladder or envelope merge is constructed.
    """
    def record(event: str, **details) -> None:
        if diagnostics is not None:
            diagnostics.append({"event": event, **details})

    timeframe = str(zone.get("tf", ""))
    source_bars = bars_by_timeframe.get(timeframe, ())
    origin_start = str(zone.get("origin_start") or "")
    origin_time = str(zone.get("origin_end") or origin_start)
    direction = zone.get("direction")
    if not source_bars or not origin_start or not origin_time or direction not in ("DEMAND", "SUPPLY"):
        record("target_search_blocked", reason="invalid_source_or_missing_history")
        return None
    if sum(str(bar.get("time", "")) == origin_start for bar in source_bars) != 1:
        record("target_search_blocked", reason="source_origin_not_unique_in_history")
        return None

    origin_close = str(zone.get("origin_end_close") or timeframe_candle_close(origin_time, timeframe))
    origin_dt = _utc(origin_close)
    checkpoint_dt = _utc(checkpoint_time) if checkpoint_time else None
    path_source = bars_by_timeframe.get("M15") or source_bars
    path_bars = []
    for bar in path_source:
        stamp = _utc(str(bar["time"]))
        if stamp >= origin_dt and (checkpoint_dt is None or stamp <= checkpoint_dt):
            path_bars.append((bar, stamp))
    departure_index = next((i for i, (bar, _) in enumerate(path_bars) if not _touches(bar, zone)), None)
    if departure_index is None:
        record("target_search_blocked", reason="source_zone_not_departed")
        return None
    return_index = next(
        (i for i in range(departure_index + 1, len(path_bars)) if _touches(path_bars[i][0], zone)),
        len(path_bars),
    )
    impulse = path_bars[departure_index:return_index]
    if not impulse:
        record("target_search_blocked", reason="empty_source_impulse")
        return None
    record(
        "source_path_resolved",
        departure_time=str(impulse[0][0]["time"]),
        first_return_time=str(path_bars[return_index][0]["time"]) if return_index < len(path_bars) else None,
    )

    opposite = "SUPPLY" if direction == "DEMAND" else "DEMAND"
    accepted_statuses = {"VISUAL_REVIEW_AGREED"}
    if allow_single_model:
        accepted_statuses.update({"GEMINI_SINGLE_PROVIDER_ACCEPTED", "SINGLE_MODEL_HISTORICAL_ACCEPTED"})
    # Repeated observations of the same timeframe/origin across distinct
    # checkpoints are one zone. Preserve the first observation verbatim;
    # never merge its bounds with later observations.
    filtered_candidates = []
    first_checkpoint_by_zone = {}
    for candidate in candidates:
        checkpoint = candidate.get("checkpoint")
        identity = (candidate.get("tf"), candidate.get("direction"), candidate.get("origin_start"))
        if checkpoint is not None and identity in first_checkpoint_by_zone:
            if first_checkpoint_by_zone[identity] != checkpoint:
                continue
        elif checkpoint is not None:
            first_checkpoint_by_zone[identity] = checkpoint
        filtered_candidates.append(candidate)

    reached: list[tuple[int, Mapping]] = []
    for candidate_index, candidate in enumerate(filtered_candidates):
        identity = {
            "candidate_index": candidate_index,
            "origin_start": candidate.get("origin_start"),
            "timeframe": candidate.get("tf"),
            "direction": candidate.get("direction"),
            "status": candidate.get("status"),
        }
        if candidate.get("status") not in accepted_statuses:
            record("candidate_rejected", reason="status_not_accepted", **identity)
            continue
        if candidate.get("direction") != opposite:
            record("candidate_rejected", reason="not_opposing_direction", **identity)
            continue
        created_open = str(candidate.get("origin_end") or candidate.get("origin_start") or "")
        if not created_open:
            record("candidate_rejected", reason="missing_origin_time", **identity)
            continue
        created_close = str(candidate.get("origin_end_close") or timeframe_candle_close(
            created_open, str(candidate.get("tf", timeframe))
        ))
        created_dt = _utc(created_close)
        if checkpoint_dt is not None and created_dt > checkpoint_dt:
            record("candidate_rejected", reason="created_after_checkpoint", **identity)
            continue
        if direction == "DEMAND" and float(candidate["low"]) <= float(zone["high"]):
            record("candidate_rejected", reason="not_beyond_source_zone", **identity)
            continue
        if direction == "SUPPLY" and float(candidate["high"]) >= float(zone["low"]):
            record("candidate_rejected", reason="not_beyond_source_zone", **identity)
            continue

        first_touch_index = next(
            (i for i, (bar, stamp) in enumerate(impulse)
             if stamp >= created_dt and _touches(bar, candidate)),
            None,
        )
        if first_touch_index is None:
            record("candidate_rejected", reason="not_reached_before_source_return", **identity)
            continue
        reached.append((first_touch_index, candidate))
        record(
            "candidate_accepted", reason="reached_before_source_return",
            first_reached_time=str(impulse[first_touch_index][0]["time"]), **identity,
        )

    if not reached:
        record("target_search_empty", reason="no_eligible_reached_candidate")
        return None
    first_index = min(index for index, _ in reached)
    first_group = [candidate for index, candidate in reached if index == first_index]
    distinct_bounds = {(float(item["low"]), float(item["high"])) for item in first_group}
    if len(distinct_bounds) > 1:
        record(
            "target_search_blocked", reason="ambiguous_same_candle_touches",
            candidate_count=len(first_group),
            touch_time=str(impulse[first_index][0]["time"]),
        )
        return None

    selected = first_group[0]
    record(
        "target_selected", reason="first_reached_opposing_zone",
        first_reached_time=str(impulse[first_index][0]["time"]),
        selected_origin_start=selected.get("origin_start"),
        target_count=1,
    )
    return selected
