"""Select only an opposing zone actually reached during the origin impulse."""
from __future__ import annotations

from typing import Mapping, Sequence
from datetime import datetime, timezone
from strategy_fidelity import timeframe_candle_close


def _utc(value):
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
) -> Mapping | None:
    """Return the first opposing zone price reached before the source-zone return.

    The path is measured on the source zone's own timeframe. The source origin
    candle is excluded, as is the first candle that returns to the source zone.
    Candidate zones must have formed before their first actual touch.
    """
    timeframe = str(zone.get("tf", ""))
    bars = bars_by_timeframe.get(timeframe, ())
    origin_time = str(zone.get("origin_end") or zone.get("origin_start", ""))
    direction = zone.get("direction")
    if not bars or not origin_time or direction not in ("DEMAND", "SUPPLY"):
        return None

    origin_indices = [i for i, bar in enumerate(bars) if str(bar.get("time", "")) == origin_time]
    if len(origin_indices) != 1:
        return None
    origin_index = origin_indices[0]

    # Find the first return to the source zone. The destination must be reached
    # before that return, not at some later point in unrelated price history.
    departure_end_index = next(
        (i for i in range(origin_index + 1, len(bars)) if not _touches(bars[i], zone)),
        None,
    )
    if departure_end_index is None:
        return None
    path_bars = bars_by_timeframe.get("M15") or bars
    origin_close = str(zone.get("origin_end_close") or
                       timeframe_candle_close(origin_time, timeframe))
    path_bars = [bar for bar in path_bars if _utc(bar["time"]) >= _utc(origin_close)]
    departure_end_index = next(
        (i for i, bar in enumerate(path_bars) if not _touches(bar, zone)),
        None,
    )
    if departure_end_index is None:
        return None
    return_index = next(
        (i for i in range(departure_end_index + 1, len(path_bars)) if _touches(path_bars[i], zone)),
        len(path_bars),
    )
    path = path_bars[departure_end_index + 1:return_index]
    if not path:
        return None

    opposite = "SUPPLY" if direction == "DEMAND" else "DEMAND"
    reached = []
    for candidate in candidates:
        if candidate.get("status") not in (None, "VISUAL_REVIEW_AGREED"):
            continue
        if candidate.get("direction") != opposite:
            continue
        created_open = str(candidate.get("origin_end") or candidate.get("origin_start", ""))
        if not created_open:
            continue
        created = str(candidate.get("origin_end_close") or
                      timeframe_candle_close(created_open, str(candidate.get("tf", timeframe))))
        if direction == "DEMAND" and float(candidate["low"]) <= float(zone["high"]):
            continue
        if direction == "SUPPLY" and float(candidate["high"]) >= float(zone["low"]):
            continue

        touch_times = [
            str(bar["time"]) for bar in path
            if _utc(bar["time"]) >= _utc(created) and _touches(bar, candidate)
        ]
        if touch_times:
            reached.append((min(touch_times), created, float(candidate["low"]), candidate))

    if not reached:
        return None
    reached.sort(key=lambda item: (item[0], item[1], item[2]))
    first_touch_time = reached[0][0]
    first_touch_group = [item for item in reached if item[0] == first_touch_time]
    # OHLC cannot reveal the intrabar order when one candle reaches distinct
    # opposing zones. Never choose an arbitrary target in that case.
    unique_bounds = {(float(item[3]["low"]), float(item[3]["high"])) for item in first_touch_group}
    if len(unique_bounds) > 1:
        return None
    return first_touch_group[0][3]
