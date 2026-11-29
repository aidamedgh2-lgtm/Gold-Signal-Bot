"""Deterministic, OHLC-only liquidity intraday research engine.

Input bars are dictionaries with UTC ISO timestamps and open/high/low/close floats.
No network access, broker execution, AI scoring, or live-alert side effects.
"""
from __future__ import annotations

from datetime import datetime, timezone
from statistics import median
from typing import Iterable


def _dt(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamps must include a timezone")
    return parsed.astimezone(timezone.utc)


def validate_bars(bars):
    if not bars:
        raise ValueError("empty candle series")
    out = []
    previous = None
    for raw in bars:
        bar = dict(raw)
        t = _dt(str(bar["time"]))
        for key in ("open", "high", "low", "close"):
            bar[key] = float(bar[key])
        if bar["high"] < max(bar["open"], bar["close"], bar["low"]):
            raise ValueError("invalid OHLC high")
        if bar["low"] > min(bar["open"], bar["close"], bar["high"]):
            raise ValueError("invalid OHLC low")
        if previous is not None and t <= previous:
            raise ValueError("bars must be strictly chronological and unique")
        previous = t
        bar["_dt"] = t
        out.append(bar)
    return out


def confirmed_pivots(bars, left=3, right=3):
    """Return pivots with the index at which they become knowable."""
    b = validate_bars(bars)
    result = []
    for i in range(left, len(b) - right):
        window = b[i-left:i+right+1]
        high, low = b[i]["high"], b[i]["low"]
        if all(high > x["high"] for j, x in enumerate(window) if j != left):
            result.append({"kind": "high", "index": i, "available_index": i+right,
                           "price": high, "time": b[i]["time"]})
        if all(low < x["low"] for j, x in enumerate(window) if j != left):
            result.append({"kind": "low", "index": i, "available_index": i+right,
                           "price": low, "time": b[i]["time"]})
    return result


def median_range(bars, end_index, lookback=20):
    start = max(0, end_index-lookback)
    sample = [x["high"]-x["low"] for x in bars[start:end_index]]
    return median(sample) if sample else None


def equal_pivot_groups(pivots, bars, kind, min_separation=5, max_separation=60):
    b = validate_bars(bars)
    selected = [p for p in pivots if p["kind"] == kind]
    groups, used = [], set()
    for i, first in enumerate(selected):
        for second in selected[i+1:]:
            distance = second["index"] - first["index"]
            if distance < min_separation or distance > max_separation:
                continue
            ref = max(first["available_index"], second["available_index"])
            tolerance_range = median_range(b, ref, 20)
            if tolerance_range is None:
                continue
            tolerance = 0.10 * tolerance_range
            if abs(first["price"]-second["price"]) <= tolerance:
                key = (first["index"], second["index"])
                if key not in used:
                    groups.append({"kind": kind, "price": (first["price"]+second["price"])/2,
                                   "indices": [first["index"], second["index"]],
                                   "available_index": ref, "tolerance": tolerance})
                    used.add(key)
    return groups


def build_pivot_liquidity_levels(bars, left=3, right=3):
    b = validate_bars(bars)
    pivots = confirmed_pivots(b, left, right)
    levels = []
    for p in pivots:
        levels.append({"kind": "BSL" if p["kind"] == "high" else "SSL",
                       "price": p["price"], "available_index": p["available_index"],
                       "source": "confirmed_swing", "origin_index": p["index"],
                       "expires_index": p["available_index"] + 5*24*4})
    for kind in ("high", "low"):
        for group in equal_pivot_groups(pivots, b, kind):
            levels.append({"kind": "BSL" if kind == "high" else "SSL",
                           "price": group["price"], "available_index": group["available_index"],
                           "source": "equal_pivots", "origin_index": group["indices"][-1],
                           "expires_index": group["available_index"] + 5*24*4})
    return levels


def detect_sweep(bar, level, prior_median_range):
    """Return bullish SSL or bearish BSL sweep after the candle has closed."""
    if prior_median_range is None or prior_median_range <= 0:
        return None
    buffer = 0.05 * prior_median_range
    if level["kind"] == "SSL" and bar["low"] <= level["price"]-buffer and bar["close"] > level["price"]:
        return {"direction": "BUY", "level": level["price"], "extreme": bar["low"]}
    if level["kind"] == "BSL" and bar["high"] >= level["price"]+buffer and bar["close"] < level["price"]:
        return {"direction": "SELL", "level": level["price"], "extreme": bar["high"]}
    return None


def h4_regime(bars, asof_index, left=3, right=3):
    b = validate_bars(bars)
    pivots = [p for p in confirmed_pivots(b, left, right) if p["available_index"] <= asof_index]
    highs = [p for p in pivots if p["kind"] == "high"]
    lows = [p for p in pivots if p["kind"] == "low"]
    if len(highs) < 2 or len(lows) < 2:
        return "unknown"
    if highs[-1]["price"] > highs[-2]["price"] and lows[-1]["price"] > lows[-2]["price"]:
        return "bull"
    if highs[-1]["price"] < highs[-2]["price"] and lows[-1]["price"] < lows[-2]["price"]:
        return "bear"
    return "range"


def bullish_engulfing(previous, current):
    return (previous["close"] < previous["open"] and
            current["close"] > current["open"] and
            current["open"] <= previous["close"] and
            current["close"] >= previous["open"] and
            current["close"] >= current["low"] + 0.75*(current["high"]-current["low"]))


def bearish_engulfing(previous, current):
    return (previous["close"] > previous["open"] and
            current["close"] < current["open"] and
            current["open"] >= previous["close"] and
            current["close"] <= previous["open"] and
            current["close"] <= current["low"] + 0.25*(current["high"]-current["low"]))


def h1_demand_supply_zones(bars, left=3, right=3, body_multiple=1.5, body_lookback=20):
    """Create zones only when a completed impulse candle breaks a confirmed pivot.

    Impulse = candle body >= 1.5 * median body of preceding 20 completed H1 bars.
    Zone = full range of the last opposite-colour candle before the impulse,
    searched back at most 6 completed H1 bars.
    """
    b = validate_bars(bars)
    pivots = confirmed_pivots(b, left, right)
    zones = []
    for i in range(body_lookback+1, len(b)):
        prior_bodies = [abs(x["close"]-x["open"]) for x in b[i-body_lookback:i]]
        baseline = median(prior_bodies)
        if baseline <= 0 or abs(b[i]["close"]-b[i]["open"]) < body_multiple*baseline:
            continue
        direction = "bull" if b[i]["close"] > b[i]["open"] else "bear"
        candidates = [p for p in pivots if p["available_index"] < i and
                      ((direction == "bull" and p["kind"] == "high" and b[i]["close"] > p["price"]) or
                       (direction == "bear" and p["kind"] == "low" and b[i]["close"] < p["price"]))]
        if not candidates:
            continue
        for j in range(i-1, max(-1, i-7), -1):
            opposite = (direction == "bull" and b[j]["close"] < b[j]["open"]) or (direction == "bear" and b[j]["close"] > b[j]["open"])
            if opposite:
                zones.append({"direction": direction, "low": b[j]["low"], "high": b[j]["high"],
                              "created_index": i, "available_index": i, "origin_index": j,
                              "break_level": candidates[-1]["price"]})
                break
    return zones


def net_rr(entry, stop, target, direction, cost=0.0):
    if (direction == "BUY" and stop >= entry) or (direction == "SELL" and stop <= entry):
        return 0.0
    risk = abs(entry-stop)
    reward = (target-entry) if direction == "BUY" else (entry-target)
    if risk <= 0 or reward <= 0:
        return 0.0
    return max(0.0, reward-cost) / (risk+cost)


def simulate_trades(bars, signals, max_trades_per_day=2, daily_stop_r=1.5,
                    max_hold_bars=288, cost_per_side=0.0):
    """Signals keyed by bar index; entry occurs at next bar open. Stop wins ties."""
    b = validate_bars(bars)
    trades, active, day, day_r, day_count = [], None, None, 0.0, 0
    for i in range(1, len(b)):
        current_day = b[i]["_dt"].date()
        if current_day != day:
            day, day_r, day_count = current_day, 0.0, 0
        if active:
            bar = b[i]
            buy = active["direction"] == "BUY"
            hit_stop = bar["low"] <= active["stop"] if buy else bar["high"] >= active["stop"]
            hit_target = bar["high"] >= active["target"] if buy else bar["low"] <= active["target"]
            timed_out = i-active["entry_index"] >= max_hold_bars or current_day.isoformat() != active["entry_day"]
            if hit_stop or hit_target or timed_out:
                if hit_stop:
                    gross_r = -1.0
                    reason = "stop"
                elif hit_target:
                    gross_r = active["gross_target_r"]
                    reason = "target"
                else:
                    move = bar["close"]-active["entry"] if buy else active["entry"]-bar["close"]
                    gross_r = move/active["risk"]
                    reason = "time_exit"
                net_r = gross_r - (2*cost_per_side/active["risk"])
                trade = {**active, "exit_time": b[i]["time"], "exit_reason": reason,
                         "gross_r": gross_r, "net_r": net_r}
                trades.append(trade)
                day_r += net_r
                active = None
        if active is None and i-1 in signals and day_count < max_trades_per_day and day_r > -daily_stop_r:
            s = signals[i-1]
            entry = b[i]["open"]
            risk = abs(entry-s["stop"])
            if risk <= 0 or s["target"] == entry:
                continue
            direction = s["direction"]
            reward = s["target"]-entry if direction == "BUY" else entry-s["target"]
            if reward <= 0:
                continue
            active = {"signal_time": b[i-1]["time"], "entry_time": b[i]["time"],
                      "entry_index": i, "entry_day": current_day.isoformat(),
                      "direction": direction, "entry": entry, "stop": s["stop"],
                      "target": s["target"], "risk": risk, "gross_target_r": reward/risk}
            day_count += 1
    if active:
        last = b[-1]
        move = last["close"]-active["entry"] if active["direction"] == "BUY" else active["entry"]-last["close"]
        gross_r = move/active["risk"]
        net_r = gross_r - (2*cost_per_side/active["risk"])
        trades.append({**active, "exit_time": last["time"], "exit_reason": "end_of_data",
                       "gross_r": gross_r, "net_r": net_r})
    return trades


def performance_metrics(trades):
    rs = [t["net_r"] for t in trades]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x < 0]
    gross_win, gross_loss = sum(wins), abs(sum(losses))
    equity = peak = drawdown = 0.0
    for r in rs:
        equity += r
        peak = max(peak, equity)
        drawdown = max(drawdown, peak-equity)
    return {"trades": len(rs), "wins": len(wins),
            "win_rate_pct": round(100*len(wins)/len(rs), 2) if rs else 0.0,
            "profit_factor": round(gross_win/gross_loss, 4) if gross_loss else None,
            "expectancy_r": round(sum(rs)/len(rs), 4) if rs else 0.0,
            "net_r": round(sum(rs), 4), "max_drawdown_r": round(drawdown, 4)}


def chronological_split(bars):
    """Index boundaries; no shuffle and no overlap."""
    n = len(bars)
    a, b = int(n*0.60), int(n*0.80)
    return {"development": (0, a), "validation": (a, b), "holdout": (b, n)}


def completed_session_levels(bars, session="day"):
    """Return prior completed UTC day/week highs and lows; never include latest session."""
    b = validate_bars(bars)
    if session not in ("day", "week"):
        raise ValueError("session must be 'day' or 'week'")
    buckets = {}
    for i, bar in enumerate(b):
        d = bar["_dt"].date()
        key = d if session == "day" else (d.isocalendar().year, d.isocalendar().week)
        buckets.setdefault(key, []).append((i, bar))
    keys = list(buckets)
    result = []
    # Latest bucket is treated as potentially incomplete and is deliberately excluded.
    for key in keys[:-1]:
        items = buckets[key]
        hi = max(x["high"] for _, x in items)
        lo = min(x["low"] for _, x in items)
        available = items[-1][0] + 1
        label = "prior_day" if session == "day" else "prior_week"
        result.extend([
            {"kind": "BSL", "price": hi, "source": label+"_high",
             "available_index": available, "expires_index": available+5*24*4},
            {"kind": "SSL", "price": lo, "source": label+"_low",
             "available_index": available, "expires_index": available+5*24*4},
        ])
    return result


def level_is_eligible(level, index, close=None, tolerance=0.0):
    if index < level["available_index"] or index > level["expires_index"]:
        return False
    if close is not None:
        if level["kind"] == "BSL" and close > level["price"]+tolerance:
            return False
        if level["kind"] == "SSL" and close < level["price"]-tolerance:
            return False
    return True


def record_sweep_once(level_id, swept_level_ids, sweep):
    """A liquidity level may trigger one sweep until caller rebuilds a new level ID."""
    if not sweep or level_id in swept_level_ids:
        return False
    swept_level_ids.add(level_id)
    return True


def m15_structure_shift(bars, index, direction, pivots=None, left=3, right=3):
    """Close-through of the latest already-confirmed opposing pivot."""
    b = validate_bars(bars)
    if not 0 <= index < len(b):
        raise IndexError("index outside candle series")
    points = pivots if pivots is not None else confirmed_pivots(b, left, right)
    if direction == "BUY":
        candidates = [p for p in points if p["kind"] == "high" and p["available_index"] < index]
        return bool(candidates and b[index]["close"] > candidates[-1]["price"])
    if direction == "SELL":
        candidates = [p for p in points if p["kind"] == "low" and p["available_index"] < index]
        return bool(candidates and b[index]["close"] < candidates[-1]["price"])
    raise ValueError("direction must be BUY or SELL")
