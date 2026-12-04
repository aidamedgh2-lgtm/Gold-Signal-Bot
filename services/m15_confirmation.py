"""Closed-M15 price-action confirmation; confirmation is NOT a seventh PDF score item."""
from __future__ import annotations
from typing import Mapping, Sequence
from strategy_fidelity import timeframe_candle_close


def _valid_bar(bar):
    o, h, l, c = (float(bar[k]) for k in ("open", "high", "low", "close"))
    if not l <= min(o, c) <= max(o, c) <= h:
        raise ValueError("invalid OHLC candle")
    return o, h, l, c


def evaluate_m15_confirmation(bars: Sequence[Mapping], zone: Mapping,
                              swing_lookback: int = 5) -> dict:
    """Accept several objective closed-candle confirmations after zone touch.

    Supported families: engulfing/outside bar, rejection wick (pin/hammer),
    morning/evening-star follow-through, doji follow-through, and close-based
    local structure break. The most recent candle is assumed closed by caller.
    """
    if len(bars) < 2:
        return {"confirmed": False, "reason": "insufficient_closed_m15_candles"}
    direction = zone.get("direction")
    if direction not in ("DEMAND", "SUPPLY"):
        return {"confirmed": False, "reason": "invalid_zone_direction"}
    try:
        low, high = float(zone["low"]), float(zone["high"])
        # Base candles are formation, not a retest; begin after the final base candle.
        origin_end = zone.get("origin_end")
        origin = str(zone.get("origin_end_close") or (
            timeframe_candle_close(origin_end, str(zone.get("tf", "M15")))
            if origin_end else zone["origin_start"]
        ))
        parsed = [_valid_bar(b) for b in bars]
        times = [str(b["time"]) for b in bars]
    except (KeyError, TypeError, ValueError):
        return {"confirmed": False, "reason": "invalid_zone_or_m15_data"}
    if not low < high or any(times[i] >= times[i+1] for i in range(len(times)-1)):
        return {"confirmed": False, "reason": "invalid_zone_bounds_or_bar_order"}

    # Use only M15 candles opening at/after the complete source base close; never use an unfinished bar.
    valid = [(bars[i], parsed[i]) for i in range(len(bars)) if times[i] > origin]
    if len(valid) < 2:
        return {"confirmed": False, "reason": "not_enough_post_origin_closed_candles"}
    recent = valid[-max(3, swing_lookback):]
    if not any(float(b["low"]) <= high and float(b["high"]) >= low for b, _ in recent):
        return {"confirmed": False, "reason": "price_has_not_returned_to_zone"}

    current_bar, (o, h, l, c) = valid[-1]
    prev_bar, (po, ph, pl, pc) = valid[-2]
    body = abs(c-o)
    rng = max(h-l, 1e-12)
    bullish = c > o
    bearish = c < o
    buy = direction == "DEMAND"
    aligned = bullish if buy else bearish
    patterns = []

    # Engulfing / outside-bar body confirmation.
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
    prev_range = max(ph-pl, 1e-12)
    prev_body = abs(pc-po)
    if prev_body <= 0.2*prev_range:
        if buy and bullish and c > ph:
            patterns.append("DOJI_OR_STAR_BULLISH_FOLLOW_THROUGH")
        if not buy and bearish and c < pl:
            patterns.append("DOJI_OR_STAR_BEARISH_FOLLOW_THROUGH")

    # Three-candle morning/evening-star family.
    if len(valid) >= 3:
        _, (a_o, a_h, a_l, a_c) = valid[-3]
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
        prior_high = max(float(b["high"]) for b, _ in prior)
        prior_low = min(float(b["low"]) for b, _ in prior)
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


def find_first_m15_confirmation(bars: Sequence[Mapping], zone: Mapping,
                                after_time: str | None = None) -> dict:
    """Chronologically return the first valid confirmation after checkpoint."""
    for index in range(1, len(bars)):
        stamp = str(bars[index].get("time", ""))
        if after_time is not None and stamp <= str(after_time):
            continue
        result = evaluate_m15_confirmation(bars[:index+1], zone)
        if result.get("confirmed") and result.get("candle_time") == stamp:
            return result
    return {"confirmed": False, "reason": "no_closed_m15_confirmation_after_checkpoint"}


# Backward-compatible names: they now evaluate all supported confirmation types.
evaluate_m15_engulfing_confirmation = evaluate_m15_confirmation
find_first_m15_engulfing_confirmation = find_first_m15_confirmation
