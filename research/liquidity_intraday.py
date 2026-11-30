"""Deterministic, OHLC-only liquidity intraday research engine.

Input bars are dictionaries with UTC ISO timestamps and open/high/low/close floats.
No network access, broker execution, AI scoring, or live-alert side effects.
"""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
from bisect import bisect_left, bisect_right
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
                zone={"direction": direction, "low": b[j]["low"], "high": b[j]["high"],
                      "created_index": i, "available_index": i, "origin_index": j,
                      "break_level": candidates[-1]["price"]}
                invalidated=len(b)
                for k in range(i+1,len(b)):
                    if (direction=="bull" and b[k]["close"]<zone["low"]) or (direction=="bear" and b[k]["close"]>zone["high"]):
                        invalidated=k
                        break
                zone["invalidated_index"]=invalidated
                zones.append(zone)
                break
    return zones


def net_rr(entry, stop, target, direction, cost=0.0):
    if (direction == "BUY" and stop >= entry) or (direction == "SELL" and stop <= entry):
        return 0.0
    risk = abs(entry-stop)
    reward = (target-entry) if direction == "BUY" else (entry-target)
    if risk <= 0 or reward <= 0:
        return 0.0
    round_trip_cost = 2.0 * cost
    return max(0.0, reward-round_trip_cost) / (risk+round_trip_cost)


def simulate_trades(bars, signals, max_trades_per_day=2, daily_stop_r=3.0,
                    max_hold_bars=288, cost_per_side=0.0, min_net_rr=0.0):
    """Signals keyed by bar index; entry occurs at next bar open. Stop wins ties."""
    b = validate_bars(bars)
    trades, active, day, day_r, day_count = [], None, None, 0.0, 0
    for i in range(1, len(b)):
        current_day = b[i]["_dt"].date()
        day_changed = day is not None and current_day != day
        had_active = active is not None
        if active:
            bar = b[i]
            crossed_day = current_day.isoformat() != active["entry_day"]
            exit_bar = b[i-1] if crossed_day else bar
            buy = active["direction"] == "BUY"
            hit_stop = (not crossed_day) and (bar["low"] <= active["stop"] if buy else bar["high"] >= active["stop"])
            hit_target = (not crossed_day) and (bar["high"] >= active["target"] if buy else bar["low"] <= active["target"])
            timed_out = crossed_day or i-active["entry_index"] >= max_hold_bars
            if hit_stop or hit_target or timed_out:
                if hit_stop:
                    stop_fill = min(active["stop"],bar["open"]) if buy else max(active["stop"],bar["open"])
                    move = stop_fill-active["entry"] if buy else active["entry"]-stop_fill
                    gross_r = move/active["risk"]
                    reason = "stop"
                elif hit_target:
                    gross_r = active["gross_target_r"]
                    reason = "target"
                else:
                    move = exit_bar["close"]-active["entry"] if buy else active["entry"]-exit_bar["close"]
                    gross_r = move/active["risk"]
                    reason = "time_exit"
                net_r = gross_r - (2*cost_per_side/active["risk"])
                trade = {**active, "exit_time": exit_bar["time"], "exit_reason": reason,
                         "gross_r": gross_r, "net_r": net_r}
                trades.append(trade)
                day_r += net_r
                active = None
        if day is None or day_changed:
            day, day_r, day_count = current_day, 0.0, 0
        can_enter = (not had_active) or day_changed
        if active is None and can_enter and i-1 in signals and day_count < max_trades_per_day and day_r > -daily_stop_r:
            s = signals[i-1]
            entry = b[i]["open"]
            risk = abs(entry-s["stop"])
            if risk <= 0 or s["target"] == entry:
                continue
            direction = s["direction"]
            if (direction == "BUY" and s["stop"] >= entry) or (direction == "SELL" and s["stop"] <= entry):
                continue
            reward = s["target"]-entry if direction == "BUY" else entry-s["target"]
            if reward <= 0 or net_rr(entry,s["stop"],s["target"],direction,cost_per_side) < min_net_rr:
                continue
            active = {"signal_time": b[i-1]["time"], "entry_time": b[i]["time"],
                      "entry_index": i, "entry_day": current_day.isoformat(),
                      "direction": direction, "entry": entry, "stop": s["stop"],
                      "target": s["target"], "risk": risk, "gross_target_r": reward/risk}
            day_count += 1
            # The entry candle itself is tradable: evaluate its high/low after the open fill.
            entry_bar=b[i]
            buy=direction=="BUY"
            entry_stop_hit=entry_bar["low"]<=s["stop"] if buy else entry_bar["high"]>=s["stop"]
            entry_target_hit=entry_bar["high"]>=s["target"] if buy else entry_bar["low"]<=s["target"]
            if entry_stop_hit or entry_target_hit:
                if entry_stop_hit:
                    stop_fill=min(s["stop"],entry_bar["open"]) if buy else max(s["stop"],entry_bar["open"])
                    move=stop_fill-entry if buy else entry-stop_fill
                    gross_r=move/risk
                    reason="stop"
                else:
                    gross_r=reward/risk
                    reason="target"
                net_r=gross_r-(2*cost_per_side/risk)
                trades.append({**active,"exit_time":entry_bar["time"],"exit_reason":reason,
                               "gross_r":gross_r,"net_r":net_r})
                day_r+=net_r
                active=None
    if active:
        last = b[-1]
        move = last["close"]-active["entry"] if active["direction"] == "BUY" else active["entry"]-last["close"]
        gross_r = move/active["risk"]
        net_r = gross_r - (2*cost_per_side/active["risk"])
        trades.append({**active, "exit_time": last["time"], "exit_reason": "end_of_data",
                       "gross_r": gross_r, "net_r": net_r})
    return trades


def filter_signals_by_entry_rr(bars, signals, cost_per_side=0.0, min_net_rr=0.0):
    """Freeze the base-cost RR eligibility using the actual next-bar entry open."""
    b = validate_bars(bars)
    eligible = {}
    for signal_index, signal in signals.items():
        entry_index = signal_index + 1
        if entry_index >= len(b):
            continue
        entry = b[entry_index]["open"]
        if net_rr(entry, signal["stop"], signal["target"],
                  signal["direction"], cost_per_side) >= min_net_rr:
            eligible[signal_index] = signal
    return eligible


def performance_metrics(trades):
    def summary(items):
        rs=[t["net_r"] for t in items]
        wins=[x for x in rs if x>0]
        losses=[x for x in rs if x<0]
        gross_win,gross_loss=sum(wins),abs(sum(losses))
        return {"trades":len(rs),"wins":len(wins),
                "win_rate_pct":round(100*len(wins)/len(rs),2) if rs else 0.0,
                "profit_factor":round(gross_win/gross_loss,4) if gross_loss else None,
                "expectancy_r":round(sum(rs)/len(rs),4) if rs else 0.0,
                "net_r":round(sum(rs),4)}
    result=summary(trades)
    equity=peak=drawdown=0.0
    for trade in trades:
        equity+=trade["net_r"]
        peak=max(peak,equity)
        drawdown=max(drawdown,peak-equity)
    holding=[]
    for trade in trades:
        if trade.get("entry_time") and trade.get("exit_time"):
            holding.append((_dt(trade["exit_time"])-_dt(trade["entry_time"])).total_seconds()/60)
    monthly={}
    for trade in trades:
        if trade.get("entry_time"):
            month=str(trade["entry_time"])[:7]
            monthly.setdefault(month,[]).append(trade)
    result["max_drawdown_r"]=round(drawdown,4)
    result["avg_holding_minutes"]=round(sum(holding)/len(holding),2) if holding else 0.0
    result["long"]=summary([t for t in trades if t.get("direction")=="BUY"])
    result["short"]=summary([t for t in trades if t.get("direction")=="SELL"])
    result["monthly"]={month:summary(items) for month,items in sorted(monthly.items())}
    return result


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
             "origin_index": items[-1][0], "available_index": available,
             "expires_index": available+5*24*4},
            {"kind": "SSL", "price": lo, "source": label+"_low",
             "origin_index": items[-1][0], "available_index": available,
             "expires_index": available+5*24*4},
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


def _latest_index_at_or_before(bars, timestamp):
    t = _dt(timestamp)
    lo, hi, found = 0, len(bars)-1, -1
    while lo <= hi:
        mid = (lo+hi)//2
        if bars[mid]["_dt"] <= t:
            found, lo = mid, mid+1
        else:
            hi = mid-1
    return found



def prepare_strategy_context(m15_bars,h1_bars,h4_bars,h1_body_multiple=1.5):
    """Precompute causal pivots, zones and liquidity pools for one parameter set."""
    if h1_body_multiple <= 0:
        raise ValueError("h1_body_multiple must be positive")
    m15,h1,h4=[validate_bars(x) for x in (m15_bars,h1_bars,h4_bars)]
    zones=h1_demand_supply_zones(h1,body_multiple=h1_body_multiple)
    levels=build_pivot_liquidity_levels(m15)
    levels+=completed_session_levels(m15,"day")
    levels+=completed_session_levels(m15,"week")
    pivots=confirmed_pivots(m15)
    highs=sorted((p for p in pivots if p["kind"]=="high"),key=lambda p:p["available_index"])
    lows=sorted((p for p in pivots if p["kind"]=="low"),key=lambda p:p["available_index"])
    active_zones={"bull":[[] for _ in h1],"bear":[[] for _ in h1]}
    for zone in zones:
        first=max(0,zone["available_index"])
        last=min(len(h1),zone.get("invalidated_index",len(h1)))
        for h1_index in range(first,last):
            active_zones[zone["direction"]][h1_index].append(zone)
    levels_by_kind={}
    levels_available={}
    levels_expiry={}
    for kind in ("BSL","SSL"):
        ordered=sorted((lv for lv in levels if lv["kind"]==kind),key=lambda lv:lv["available_index"])
        levels_by_kind[kind]=ordered
        levels_available[kind]=[lv["available_index"] for lv in ordered]
        levels_expiry[kind]=[lv["expires_index"] for lv in ordered]
    return {"zones":zones,"levels":levels,"pivots":pivots,
            "active_zones_by_h1":active_zones,
            "levels_by_kind":levels_by_kind,"levels_available":levels_available,
            "levels_expiry":levels_expiry,
            "high_pivots":highs,"low_pivots":lows,
            "high_available":[p["available_index"] for p in highs],
            "low_available":[p["available_index"] for p in lows],
            "h4_regime_cache":{}}


def _eligible_liquidity_levels(context,kind,index,close,tolerance):
    levels=context["levels_by_kind"][kind]
    first=bisect_left(context["levels_expiry"][kind],index)
    last=bisect_right(context["levels_available"][kind],index)
    return [lv for lv in levels[first:last]
            if level_is_eligible(lv,index,close,tolerance=tolerance)]


def _m15_shift_fast(bars,index,direction,context):
    key="high" if direction=="BUY" else "low"
    points=context["high_pivots"] if key=="high" else context["low_pivots"]
    available=context["high_available"] if key=="high" else context["low_available"]
    pos=bisect_left(available,index)-1
    if pos<0:
        return False
    level=points[pos]["price"]
    return bars[index]["close"]>level if direction=="BUY" else bars[index]["close"]<level


def _pending_sweep_valid(pending,index,direction,zone_active,max_bars=4):
    return bool(pending and direction==pending["direction"] and
                0 < index-pending["index"] <= max_bars and zone_active)


def _find_engulfing_index(m5,m5_times,start_time,deadline,direction):
    start=max(1,bisect_right(m5_times,start_time))
    end=bisect_left(m5_times,deadline)
    for j in range(start,min(end,len(m5))):
        valid=bullish_engulfing(m5[j-1],m5[j]) if direction=="BUY" else bearish_engulfing(m5[j-1],m5[j])
        if valid:
            return j
    return None


def _select_target_level(context, direction, index, close, tolerance, entry_reference,
                        stop, cost_per_side, min_net_rr):
    """Select the nearest still-eligible opposing liquidity level at confirmation time."""
    kind = "BSL" if direction == "BUY" else "SSL"
    levels = _eligible_liquidity_levels(context, kind, index, close, tolerance)
    prices = [lv["price"] for lv in levels
              if (lv["price"] > entry_reference if direction == "BUY"
                  else lv["price"] < entry_reference)]
    prices = sorted(set(prices), reverse=(direction == "SELL"))
    for price in prices:
        if net_rr(entry_reference, stop, price, direction, cost_per_side) >= min_net_rr:
            return price
    return None


def generate_signals(m5_bars, m15_bars, h1_bars, h4_bars, require_sweep=True,
                     cost_per_side=0.0, min_net_rr=2.0, execution_buffer_fraction=0.05,
                     context=None, diagnostics=None, sweep_to_mss_max_bars=4,
                     m5_confirmation_window_minutes=60):
    """Generate close-confirmed M5 entries from M15/H1/H4 context.

    B model stores a reclaimed M15 liquidity sweep and waits up to four M15 bars
    for a later structure-shift close. Both models then wait up to 60 minutes
    for a completed M5 engulfing candle. Entry is the following M5 open.
    """
    m5, m15, h1, h4 = [validate_bars(x) for x in (m5_bars, m15_bars, h1_bars, h4_bars)]
    if any(b[i]["_dt"] <= b[i-1]["_dt"] for b in (m5,m15,h1,h4) for i in range(1,len(b))):
        raise ValueError("timeframes must be strictly chronological")
    context=context or prepare_strategy_context(m15,h1,h4)
    zones,levels=context["zones"],context["levels"]
    m5_times=[x["_dt"] for x in m5]
    stats={"m15_bars":len(m15),"h4_bull_bars":0,"h4_bear_bars":0,
           "zone_interactions":0,"m15_structure_shifts":0,"sweep_events":0,
           "sequential_sweep_mss_confirmations":0,"m5_engulf_confirmations":0,
           "eligible_target_candidates":0,"rr_qualified_setups":0,"signals":0}
    signals={}
    swept_ids=set()
    pending=None
    for i,bar in enumerate(m15):
        h4_i=_latest_index_at_or_before(h4,bar["time"])
        h1_i=_latest_index_at_or_before(h1,bar["time"])
        if h4_i<0 or h1_i<0:
            pending=None
            continue
        if h4_i not in context["h4_regime_cache"]:
            context["h4_regime_cache"][h4_i]=h4_regime(h4,h4_i)
        regime=context["h4_regime_cache"][h4_i]
        if regime not in ("bull","bear"):
            pending=None
            continue
        direction="BUY" if regime=="bull" else "SELL"
        stats["h4_bull_bars" if direction=="BUY" else "h4_bear_bars"]+=1
        zone_direction="bull" if direction=="BUY" else "bear"
        active_zones=context["active_zones_by_h1"][zone_direction][h1_i]
        current_touch=[z for z in active_zones if bar["low"]<=z["high"] and bar["high"]>=z["low"]]
        if current_touch:
            stats["zone_interactions"]+=1
        prior_range=median_range(m15,i,20)
        zone=None
        sweep=None
        swept_level=None
        setup_index=i
        sweep_range=prior_range
        setup=False

        if require_sweep:
            pending_zone_active=bool(pending and zone_is_active(pending["zone"],h1,h1_i))
            if pending and not _pending_sweep_valid(pending,i,direction,pending_zone_active,sweep_to_mss_max_bars):
                pending=None
            if pending and _m15_shift_fast(m15,i,direction,context):
                zone=pending["zone"]
                sweep=pending["sweep"]
                swept_level=pending["swept_level"]
                sweep_range=pending["median_range"]
                setup=True
                stats["m15_structure_shifts"]+=1
                stats["sequential_sweep_mss_confirmations"]+=1
                pending=None
            if not setup:
                if pending is None and current_touch:
                    wanted="SSL" if direction=="BUY" else "BSL"
                    candidates=_eligible_liquidity_levels(context,wanted,i,bar["close"],0.10*(prior_range or 0.0))
                    for lv in candidates:
                        candidate=detect_sweep(bar,lv,prior_range)
                        if candidate:
                            level_id=(lv["kind"],lv["source"],lv.get("origin_index",lv["available_index"]),lv["price"])
                            if record_sweep_once(level_id,swept_ids,candidate):
                                pending={"index":i,"direction":direction,"sweep":candidate,
                                         "swept_level":lv,"zone":current_touch[-1],
                                         "median_range":prior_range}
                                stats["sweep_events"]+=1
                                break
                continue
        else:
            if not current_touch or not _m15_shift_fast(m15,i,direction,context):
                continue
            zone=current_touch[-1]
            setup=True
            stats["m15_structure_shifts"]+=1

        if not setup or zone is None:
            continue
        pivot_points=context["high_pivots"] if direction=="BUY" else context["low_pivots"]
        pivot_available=context["high_available"] if direction=="BUY" else context["low_available"]
        pivot_pos=bisect_left(pivot_available,i)-1
        if pivot_pos<0:
            continue
        pivot_level=pivot_points[pivot_pos]["price"]
        deadline=bar["_dt"]+timedelta(minutes=m5_confirmation_window_minutes)
        j=_find_engulfing_index(m5,m5_times,bar["_dt"],deadline,direction)
        if j is None:
            continue
        # The setup remains valid only while the higher-timeframe regime, H1 zone,
        # and broken M15 structure remain intact at the M5 confirmation close.
        confirm_time=m5[j]["time"]
        confirm_h4_i=_latest_index_at_or_before(h4,confirm_time)
        confirm_h1_i=_latest_index_at_or_before(h1,confirm_time)
        if confirm_h4_i<0 or confirm_h1_i<0:
            continue
        if confirm_h4_i not in context["h4_regime_cache"]:
            context["h4_regime_cache"][confirm_h4_i]=h4_regime(h4,confirm_h4_i)
        confirm_regime=context["h4_regime_cache"][confirm_h4_i]
        if confirm_regime!=regime or not zone_is_active(zone,h1,confirm_h1_i):
            continue
        confirm_m15_i=_latest_index_at_or_before(m15,confirm_time)
        invalidated=False
        for k in range(i+1,confirm_m15_i+1):
            if (direction=="BUY" and m15[k]["close"]<=pivot_level) or (direction=="SELL" and m15[k]["close"]>=pivot_level):
                invalidated=True
                break
        if invalidated:
            continue
        stats["m5_engulf_confirmations"]+=1
        entry_reference=m5[j]["close"]
        buffer=(sweep_range or prior_range or 0.0)*execution_buffer_fraction
        if sweep:
            stop=sweep["extreme"]-buffer if direction=="BUY" else sweep["extreme"]+buffer
        else:
            stop=zone["low"]-buffer if direction=="BUY" else zone["high"]+buffer
        # Revalidate opposing liquidity at the M15 bar containing the M5
        # confirmation close. A target swept/broken while waiting for engulfing
        # must not remain available merely because it existed at setup time.
        confirm_bar=m15[confirm_m15_i]
        confirm_range=median_range(m15,confirm_m15_i,20)
        tolerance=0.10*(confirm_range or 0.0)
        opposite_kind="BSL" if direction=="BUY" else "SSL"
        target_levels=_eligible_liquidity_levels(
            context,opposite_kind,confirm_m15_i,confirm_bar["close"],tolerance)
        stats["eligible_target_candidates"]+=len(target_levels)
        target=_select_target_level(
            context,direction,confirm_m15_i,confirm_bar["close"],tolerance,
            entry_reference,stop,cost_per_side,min_net_rr)
        if target is None:
            continue
        stats["rr_qualified_setups"]+=1
        if j in signals:
            continue
        signals[j]={"direction":direction,"stop":stop,"target":target,
                    "require_sweep":require_sweep,"sweep":sweep,
                    "swept_level":swept_level,"zone":zone,
                    "m15_signal_time":bar["time"],"regime":regime,
                    "m15_pivot_level":pivot_level,"confirmation_time":confirm_time}
        stats["signals"]+=1
    if diagnostics is not None:
        diagnostics.update(stats)
    return signals


def load_ohlc_csv(path):
    """Read CSV with columns time,open,high,low,close; timestamps are candle close UTC."""
    import csv
    with open(path, newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise ValueError(f"no rows in {path}")
    return validate_bars(rows)


def audit_coverage(bars, timeframe_minutes):
    b = validate_bars(bars)
    expected = timeframe_minutes * 60
    gaps, scheduled_breaks, weekend_breaks = [], [], []
    for i in range(1, len(b)):
        seconds = (b[i]["_dt"]-b[i-1]["_dt"]).total_seconds()
        previous, current = b[i-1]["_dt"], b[i]["_dt"]
        if seconds <= expected*1.5 or seconds > 72*3600:
            continue
        weekend_break=(seconds>expected*1.5 and previous.weekday() in (4,5) and current.weekday() in (6,0))
        daily_break=(seconds>expected*1.5 and seconds<=90*60 and 21<=previous.hour<=23)
        item={"from":b[i-1]["time"],"to":b[i]["time"],
              "duration_hours":round(seconds/3600,2),
              "missing_intervals_estimate":max(0,round(seconds/expected)-1)}
        if weekend_break:
            weekend_breaks.append(item)
        elif daily_break:
            scheduled_breaks.append(item)
        else:
            gaps.append(item)
    return {"candles": len(b), "first_close_utc": b[0]["time"],
            "last_close_utc": b[-1]["time"], "intraday_gaps": gaps,
            "scheduled_daily_breaks": scheduled_breaks,
            "scheduled_weekend_breaks": weekend_breaks,
            "timeframe_minutes": timeframe_minutes}


def _slice_simulation(bars, signals, start_time, end_time, cost_per_side,
                      min_net_rr=0.0, daily_stop_r=3.0):
    selected = {}
    for index, signal in signals.items():
        signal_time = _dt(bars[index]["time"])
        if _dt(start_time) < signal_time <= _dt(end_time):
            selected[index] = signal
    # Keep all candles through end_time so any selected trade is replayed chronologically.
    end_index = max(i for i,x in enumerate(bars) if x["_dt"] <= _dt(end_time))
    replay = bars[:end_index+1]
    trades = simulate_trades(replay, selected, cost_per_side=cost_per_side,
                             min_net_rr=min_net_rr, daily_stop_r=daily_stop_r)
    return [t for t in trades if _dt(t["signal_time"]) > _dt(start_time)]


def run_ab_backtest(m5, m15, h1, h4, cost_per_side=0.0, min_net_rr=2.0):
    """Run A/B on identical data and chronological 60/20/20 windows."""
    m5, m15, h1, h4 = [validate_bars(x) for x in (m5,m15,h1,h4)]
    split = chronological_split(m5)
    windows = {}
    names = list(split)
    for k, name in enumerate(names):
        a, z = split[name]
        if z <= a:
            continue
        start_time = (m5[a]["_dt"] - timedelta(microseconds=1)).isoformat() if a == 0 else m5[a-1]["time"]
        end_time = m5[z-1]["time"]
        windows[name] = (start_time, end_time)
    outputs = {"coverage": {
        "M5": audit_coverage(m5,5), "M15": audit_coverage(m15,15),
        "H1": audit_coverage(h1,60), "H4": audit_coverage(h4,240)},
        "splits": {}, "cost_sensitivity": {}, "diagnostics": {}}
    outputs["split_windows"]={name:{"start":start,"end":end,
                                   "bars":split[name][1]-split[name][0]}
                              for name,(start,end) in windows.items()}
    variants = {"A_technical_control": False, "B_liquidity_sweep": True}
    context=prepare_strategy_context(m15,h1,h4)
    generated={}
    for name,flag in variants.items():
        diag={}
        generated[name]=generate_signals(m5,m15,h1,h4,require_sweep=flag,
                                          cost_per_side=cost_per_side,min_net_rr=min_net_rr,
                                          context=context,diagnostics=diag)
        outputs["diagnostics"][name]=diag
    for split_name,(start,end) in windows.items():
        outputs["splits"][split_name] = {}
        for variant, signals in generated.items():
            trades = _slice_simulation(m5,signals,start,end,cost_per_side,min_net_rr)
            outputs["splits"][split_name][variant] = {
                "metrics": performance_metrics(trades), "trades": trades}
    # Fixed-signal cost stress: hold the exact base-cost signal set constant.
    # This isolates the effect of execution costs on PnL without changing trade selection.
    fixed_eligible = {
        variant: filter_signals_by_entry_rr(m5,signals,cost_per_side,min_net_rr)
        for variant,signals in generated.items()
    }
    outputs["cost_sensitivity_method"] = (
        "Signals generated once at base costs and pre-filtered once by base-cost "
        "net RR at the actual next-bar open; the same eligible signal set is "
        "replayed at every cost level with the daily loss stop disabled so higher "
        "costs cannot suppress later trades and create a false improvement. "
        "Single-position sequencing and the daily trade cap remain active."
    )
    for multiplier in (1.0,1.5,2.0):
        outputs["cost_sensitivity"][str(multiplier)+"x"] = {}
        for variant,signals in fixed_eligible.items():
            trades = _slice_simulation(m5,signals,(m5[0]["_dt"]-timedelta(microseconds=1)).isoformat(),m5[-1]["time"],
                                       cost_per_side*multiplier,0.0,daily_stop_r=float("inf"))
            outputs["cost_sensitivity"][str(multiplier)+"x"][variant] = performance_metrics(trades)

    # Separate cost-aware selection analysis: higher costs may reject setups whose
    # net RR falls below the minimum. These are different trades, not a pure cost stress.
    outputs["cost_aware_selection"] = {}
    for multiplier in (1.0,1.5,2.0):
        outputs["cost_aware_selection"][str(multiplier)+"x"] = {}
        for variant,flag in variants.items():
            signals = generate_signals(m5,m15,h1,h4,require_sweep=flag,
                                       cost_per_side=cost_per_side*multiplier,min_net_rr=min_net_rr,
                                       context=context)
            trades = _slice_simulation(m5,signals,m5[0]["time"],m5[-1]["time"],
                                       cost_per_side*multiplier,min_net_rr)
            outputs["cost_aware_selection"][str(multiplier)+"x"][variant] = performance_metrics(trades)
    holdout_split=outputs["splits"].get("holdout",{})
    outputs["holdout_sample"]={}
    for variant_name in variants:
        holdout_metrics=holdout_split.get(variant_name,{}).get("metrics",{})
        holdout_count=holdout_metrics.get("trades",0)
        outputs["holdout_sample"][variant_name]={"trades":holdout_count,
                                                  "target_trades":100,
                                                  "status":"target_met" if holdout_count>=100 else "insufficient_sample"}
    outputs["settings"] = {"base_cost_per_side_price_units": cost_per_side,
                           "minimum_net_rr": min_net_rr,
                           "timestamp_semantics": "candle close UTC",
                           "holdout_trade_target": 100,
                           "max_trades_per_utc_day": 2,
                           "risk_assumption_per_trade_pct": 0.5,
                           "daily_loss_limit_assumption_pct": 1.5,
                           "daily_stop_r": 3.0,
                           "risk_model": "R-normalized research simulation; no lot sizing or account-currency PnL",
                           "h4_regime": "last two confirmed swing highs and lows",
                           "h1_impulse_body_multiple": 1.5,
                           "h1_impulse_median_lookback": 20,
                           "h1_opposing_candle_search_bars": 6,
                           "pivot_left_right_bars": 3,
                           "liquidity_sweep_penetration_fraction": 0.05,
                           "equal_pivot_tolerance_fraction": 0.10,
                           "liquidity_level_expiry_trading_days": 5,
                           "fundamental_news_filter": "disabled; no verified historical event calendar",
                           "volume_usage": "none; spot feed has no consolidated global gold volume"}
    return outputs


def zone_is_active(zone, bars, asof_index):
    """A demand/supply zone is invalid after a completed H1 close through its distal edge."""
    if asof_index < zone["available_index"] or asof_index >= len(bars):
        return False
    if "invalidated_index" in zone:
        return asof_index < zone["invalidated_index"]
    b = validate_bars(bars)
    for i in range(zone["created_index"]+1, asof_index+1):
        if zone["direction"] == "bull" and b[i]["close"] < zone["low"]:
            return False
        if zone["direction"] == "bear" and b[i]["close"] > zone["high"]:
            return False
    return True
