"""Closed-M15 price-action confirmation; confirmation is NOT a seventh PDF score item."""
from __future__ import annotations
from typing import Mapping, Sequence
from datetime import datetime, timezone
from strategy_fidelity import timeframe_candle_close


def _utc(value):
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def _valid_bar(bar):
    o, h, l, c = (float(bar[k]) for k in ("open", "high", "low", "close"))
    if not l <= min(o, c) <= max(o, c) <= h:
        raise ValueError("invalid OHLC candle")
    return o, h, l, c


def evaluate_m15_confirmation(bars: Sequence[Mapping], zone: Mapping,
                              swing_lookback: int = 5,
                              not_before_time: str | None = None) -> dict:
    """Accept several objective closed-candle confirmations after zone touch.

    Supported families: engulfing/outside bar, rejection wick (pin/hammer),
    morning/evening-star follow-through, doji follow-through, and close-based
    local structure break. The most recent candle is assumed closed by caller.
    """
    if not bars:
        return {"confirmed": False, "reason": "insufficient_closed_m15_candles"}
    direction = zone.get("direction")
    if direction not in ("DEMAND", "SUPPLY"):
        return {"confirmed": False, "reason": "invalid_zone_direction"}
    try:
        low, high = float(zone["low"]), float(zone["high"])
        # Base candles are formation, not a retest; begin after the final base candle.
        origin_end = zone.get("origin_end") or zone["origin_start"]
        origin = str(zone.get("origin_end_close") or
                     timeframe_candle_close(origin_end, str(zone.get("tf", "M15"))))
        origin_dt = _utc(origin)
        not_before_dt = _utc(not_before_time) if not_before_time is not None else None
        parsed = [_valid_bar(b) for b in bars]
        times = [str(b["time"]) for b in bars]
        time_values = [_utc(value) for value in times]
    except (KeyError, TypeError, ValueError):
        return {"confirmed": False, "reason": "invalid_zone_or_m15_data"}
    if not low < high or any(times[i] >= times[i+1] for i in range(len(times)-1)):
        return {"confirmed": False, "reason": "invalid_zone_bounds_or_bar_order"}

    # Use only M15 candles opening at/after the complete source base close; never use an unfinished bar.
    valid = [(bars[i], parsed[i], time_values[i])
             for i in range(len(bars)) if time_values[i] >= origin_dt]
    if not valid:
        return {"confirmed": False, "reason": "not_enough_post_origin_closed_candles"}
    # No arbitrary five-candle expiry is imposed: the strategy does not
    # define a time limit between the post-checkpoint retest and confirmation.
    touch_bars = [item for item in valid
                  if (not_before_dt is None or item[2] >= not_before_dt)]
    if not any(float(b["low"]) <= high and float(b["high"]) >= low
               for b, _, _ in touch_bars):
        return {"confirmed": False, "reason": "price_has_not_returned_to_zone"}

    current_bar, (o, h, l, c), _ = valid[-1]
    previous = valid[-2] if len(valid) >= 2 else None
    body = abs(c-o)
    rng = max(h-l, 1e-12)
    bullish = c > o
    bearish = c < o
    buy = direction == "DEMAND"
    aligned = bullish if buy else bearish
    patterns = []

    # Engulfing / outside-bar body confirmation.
    if previous is not None:
        prev_bar, (po, ph, pl, pc), _ = previous
        prev_bull = pc > po
        if buy and pc < po and bullish and o <= pc and c >= po:
            patterns.append("BULLISH_ENGULFING")
        if not buy and prev_bull and bearish and o >= pc and c <= po:
            patterns.append("BEARISH_ENGULFING")
        if buy and bullish and h > ph and l < pl:
            patterns.append("BULLISH_OUTSIDE_BAR")
        if not buy and bearish and h > ph and l < pl:
            patterns.append("BEARISH_OUTSIDE_BAR")

    # Rejection wick: dominant wick >= 2x body, body in directional end-quarter.
    lower_wick = min(o, c) - l
    upper_wick = h - max(o, c)
    if body > 0 and buy and bullish and lower_wick >= 2*body and max(o,c) >= l + 0.65*rng:
        patterns.append("BULLISH_REJECTION_WICK")
    if body > 0 and not buy and bearish and upper_wick >= 2*body and min(o,c) <= l + 0.35*rng:
        patterns.append("BEARISH_REJECTION_WICK")

    # Doji / star follow-through: small prior body then directional close through its range.
    if previous is not None:
        prev_bar, (po, ph, pl, pc), _ = previous
        prev_range = max(ph-pl, 1e-12)
        prev_body = abs(pc-po)
        if prev_body <= 0.2*prev_range:
            if buy and bullish and c > ph:
                patterns.append("DOJI_OR_STAR_BULLISH_FOLLOW_THROUGH")
            if not buy and bearish and c < pl:
                patterns.append("DOJI_OR_STAR_BEARISH_FOLLOW_THROUGH")

    # Three-candle morning/evening-star family.
    if len(valid) >= 3:
        _, (a_o, a_h, a_l, a_c), _ = valid[-3]
        mid_range = max(ph-pl, 1e-12)
        mid_small = abs(pc-po) <= 0.35*mid_range
        midpoint = (a_o+a_c)/2
        if buy and a_c < a_o and mid_small and bullish and c > midpoint:
            patterns.append("MORNING_STAR")
        if not buy and a_c > a_o and mid_small and bearish and c < midpoint:
            patterns.append("EVENING_STAR")

    # Structure break is a closed-candle close beyond preceding local extremes.
    prior = valid[-(swing_lookback+1):-1]
    if len(prior) >= 2:
        prior_high = max(float(b["high"]) for b, _, _ in prior)
        prior_low = min(float(b["low"]) for b, _, _ in prior)
        if buy and aligned and c > prior_high:
            patterns.append("BULLISH_STRUCTURE_BREAK")
        if not buy and aligned and c < prior_low:
            patterns.append("BEARISH_STRUCTURE_BREAK")

    if not patterns:
        return {"confirmed": False, "reason": "no_supported_closed_candle_confirmation"}
    return {
        "confirmed": True,
        "reason": "closed_m15_price_action_confirmation",
        "confirmation_type": patterns[0],
        "confirmation_types": patterns,
        "candle_time": str(current_bar["time"]),
        "confirmation_close": c,
        "direction": "BUY" if buy else "SELL",
    }


def _evaluate_current_valid_bar(valid, zone, swing_lookback=5):
    """Evaluate only the newest prevalidated post-origin candle in O(1)."""
    current_bar, (o, h, l, c), _ = valid[-1]
    previous = valid[-2] if len(valid) >= 2 else None
    body = abs(c-o)
    rng = max(h-l, 1e-12)
    bullish, bearish = c > o, c < o
    buy = zone["direction"] == "DEMAND"
    aligned = bullish if buy else bearish
    patterns = []
    if previous is not None:
        _bar, (po, ph, pl, pc), _ = previous
        prev_bull = pc > po
        if buy and pc < po and bullish and o <= pc and c >= po:
            patterns.append("BULLISH_ENGULFING")
        if not buy and prev_bull and bearish and o >= pc and c <= po:
            patterns.append("BEARISH_ENGULFING")
        if buy and bullish and h > ph and l < pl:
            patterns.append("BULLISH_OUTSIDE_BAR")
        if not buy and bearish and h > ph and l < pl:
            patterns.append("BEARISH_OUTSIDE_BAR")
    lower_wick, upper_wick = min(o, c)-l, h-max(o, c)
    if body > 0 and buy and bullish and lower_wick >= 2*body and max(o,c) >= l + 0.65*rng:
        patterns.append("BULLISH_REJECTION_WICK")
    if body > 0 and not buy and bearish and upper_wick >= 2*body and min(o,c) <= l + 0.35*rng:
        patterns.append("BEARISH_REJECTION_WICK")
    if previous is not None:
        _bar, (po, ph, pl, pc), _ = previous
        prev_range, prev_body = max(ph-pl, 1e-12), abs(pc-po)
        if prev_body <= 0.2*prev_range:
            if buy and bullish and c > ph:
                patterns.append("DOJI_OR_STAR_BULLISH_FOLLOW_THROUGH")
            if not buy and bearish and c < pl:
                patterns.append("DOJI_OR_STAR_BEARISH_FOLLOW_THROUGH")
    if len(valid) >= 3:
        _bar, (a_o, _a_h, _a_l, a_c), _ = valid[-3]
        mid_range = max(ph-pl, 1e-12)
        mid_small = abs(pc-po) <= 0.35*mid_range
        midpoint = (a_o+a_c)/2
        if buy and a_c < a_o and mid_small and bullish and c > midpoint:
            patterns.append("MORNING_STAR")
        if not buy and a_c > a_o and mid_small and bearish and c < midpoint:
            patterns.append("EVENING_STAR")
    prior = valid[-(swing_lookback+1):-1]
    if len(prior) >= 2:
        prior_high = max(float(b["high"]) for b, _, _ in prior)
        prior_low = min(float(b["low"]) for b, _, _ in prior)
        if buy and aligned and c > prior_high:
            patterns.append("BULLISH_STRUCTURE_BREAK")
        if not buy and aligned and c < prior_low:
            patterns.append("BEARISH_STRUCTURE_BREAK")
    if not patterns:
        return {"confirmed": False, "reason": "no_supported_closed_candle_confirmation"}
    return {
        "confirmed": True, "reason": "closed_m15_price_action_confirmation",
        "confirmation_type": patterns[0], "confirmation_types": patterns,
        "candle_time": str(current_bar["time"]), "confirmation_close": c,
        "direction": "BUY" if buy else "SELL",
    }


def find_first_m15_confirmation(bars: Sequence[Mapping], zone: Mapping,
                                after_time: str | None = None) -> dict:
    """Return the first confirmation with one chronological O(N) pass."""
    default = {"confirmed": False, "reason": "no_closed_m15_confirmation_after_checkpoint"}
    if not bars:
        return default
    not_before_dt = _utc(after_time) if after_time is not None else None
    first_eligible = 0
    timestamp_cache = []
    if not_before_dt is not None:
        first_eligible = None
        for index, bar in enumerate(bars):
            stamp_dt = _utc(str(bar.get("time", "")))
            timestamp_cache.append(stamp_dt)
            if stamp_dt >= not_before_dt:
                first_eligible = index
                break
        if first_eligible is None:
            return default
    if zone.get("direction") not in ("DEMAND", "SUPPLY"):
        return {"confirmed": False, "reason": "invalid_zone_direction"}
    try:
        low, high = float(zone["low"]), float(zone["high"])
        origin_end = zone.get("origin_end") or zone["origin_start"]
        origin = str(zone.get("origin_end_close") or
                     timeframe_candle_close(origin_end, str(zone.get("tf", "M15"))))
        origin_dt = _utc(origin)
        if not low < high:
            return {"confirmed": False, "reason": "invalid_zone_bounds_or_bar_order"}
    except (KeyError, TypeError, ValueError):
        return {"confirmed": False, "reason": "invalid_zone_or_m15_data"}
    valid, touch_seen = [], False
    previous_time_text = None
    last_reason = default["reason"]
    for index, bar in enumerate(bars):
        stamp = str(bar.get("time", ""))
        try:
            stamp_dt = timestamp_cache[index] if index < len(timestamp_cache) else _utc(stamp)
            parsed = _valid_bar(bar)
        except (KeyError, TypeError, ValueError):
            return {"confirmed": False, "reason": "invalid_zone_or_m15_data"}
        if previous_time_text is not None and previous_time_text >= stamp:
            return {"confirmed": False, "reason": "invalid_zone_bounds_or_bar_order"}
        previous_time_text = stamp
        if stamp_dt >= origin_dt:
            valid.append((bar, parsed, stamp_dt))
            if not_before_dt is None or stamp_dt >= not_before_dt:
                if float(bar["low"]) <= high and float(bar["high"]) >= low:
                    touch_seen = True
        if index < first_eligible:
            continue
        if not valid:
            last_reason = "not_enough_post_origin_closed_candles"
            continue
        if not touch_seen:
            last_reason = "price_has_not_returned_to_zone"
            continue
        result = _evaluate_current_valid_bar(valid, zone, 5)
        if result.get("confirmed") and result.get("candle_time") == stamp:
            return result
        last_reason = result.get("reason", last_reason)
    return {"confirmed": False, "reason": last_reason}


# Backward-compatible names: they now evaluate all supported confirmation types.
evaluate_m15_engulfing_confirmation = evaluate_m15_confirmation
find_first_m15_engulfing_confirmation = find_first_m15_confirmation
