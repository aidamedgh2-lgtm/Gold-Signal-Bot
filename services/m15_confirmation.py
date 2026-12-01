"""Strict closed-candle M15 engulfing confirmation for a Supply/Demand zone.

This is an entry gate requested by the user, separate from the PDF's six-point
zone score. It never invents an entry, stop, target, or broker order.
"""
from __future__ import annotations

from typing import Mapping, Sequence


def evaluate_m15_engulfing_confirmation(
    bars: Sequence[Mapping], zone: Mapping
) -> dict:
    """Confirm only when the latest two closed M15 candles form a zone rejection.

    DEMAND: prior bearish body, latest bullish body engulfs it, and at least
    one of the two pattern candles overlaps the demand zone. The engulfing
    candle must be closed before this function is called. SUPPLY: exact inverse.
    """
    if len(bars) < 2:
        return {"confirmed": False, "reason": "insufficient_m15_closed_candles"}

    direction = zone.get("direction")
    try:
        low, high = float(zone["low"]), float(zone["high"])
        previous, current = bars[-2], bars[-1]
        previous_time = str(previous["time"])
        po, pc = float(previous["open"]), float(previous["close"])
        ph, pl = float(previous["high"]), float(previous["low"])
        co, cc = float(current["open"]), float(current["close"])
        ch, cl = float(current["high"]), float(current["low"])
        current_time = str(current["time"])
        origin_time = str(zone["origin_start"])
    except (KeyError, TypeError, ValueError):
        return {"confirmed": False, "reason": "invalid_zone_or_m15_data"}

    if direction not in ("DEMAND", "SUPPLY") or not low < high:
        return {"confirmed": False, "reason": "invalid_zone_direction_or_bounds"}
    if previous_time <= origin_time or current_time <= origin_time:
        return {"confirmed": False, "reason": "pattern_candles_not_after_zone_origin"}

    previous_touched = pl <= high and ph >= low
    current_touched = cl <= high and ch >= low
    if not (previous_touched or current_touched):
        return {"confirmed": False, "reason": "engulfing_pattern_did_not_touch_zone"}

    if direction == "DEMAND":
        previous_bearish = pc < po
        current_bullish = cc > co
        engulfed = co <= pc and cc >= po
        # A completed bullish engulfing body is the confirmation; no extra
        # close-beyond-zone rule is added because the user did not specify it.
    else:
        previous_bearish = pc > po
        current_bullish = cc < co
        engulfed = co >= pc and cc <= po
        # A completed bearish engulfing body is the confirmation.

    if not previous_bearish:
        return {"confirmed": False, "reason": "previous_candle_not_opposite_color"}
    if not current_bullish:
        return {"confirmed": False, "reason": "engulfing_candle_wrong_direction"}
    if not engulfed:
        return {"confirmed": False, "reason": "body_did_not_engulf_previous_body"}

    return {
        "confirmed": True,
        "reason": "closed_m15_engulfing_rejection_confirmed",
        "candle_time": current_time,
        "confirmation_close": cc,
        "direction": "BUY" if direction == "DEMAND" else "SELL",
    }


def find_first_m15_engulfing_confirmation(
    bars: Sequence[Mapping], zone: Mapping, after_time: str | None = None
) -> dict:
    """Find the first completed M15 engulfing confirmation after a checkpoint."""
    for index in range(1, len(bars)):
        pair = bars[index - 1:index + 1]
        if after_time is not None and str(pair[-1].get("time", "")) <= str(after_time):
            continue
        result = evaluate_m15_engulfing_confirmation(pair, zone)
        if result.get("confirmed"):
            return result
    return {
        "confirmed": False,
        "reason": "no_closed_m15_engulfing_confirmation_after_checkpoint",
    }
