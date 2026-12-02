"""Conservative OHLC execution simulator for PDF-qualified market or pending entries.

This module does not discover zones or score the strategy. It only simulates
orders that have already passed the complete PDF rubric. No broker execution.
"""
from __future__ import annotations

from math import isfinite
from typing import Any, Iterable, Mapping


def _price(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(float(value)):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def _validate_bars(bars: Iterable[Mapping[str, Any]]) -> list[dict]:
    result = []
    previous = None
    for raw in bars:
        bar = dict(raw)
        stamp = str(bar.get("time", ""))
        if not stamp or (previous is not None and stamp <= previous):
            raise ValueError("bars must have unique, strictly increasing time values")
        o, h, l, c = (_price(bar.get(k), k) for k in ("open", "high", "low", "close"))
        if l > min(o, c) or h < max(o, c) or l > h:
            raise ValueError(f"invalid OHLC candle at {stamp}")
        result.append({"time": stamp, "open": o, "high": h, "low": l, "close": c})
        previous = stamp
    return result


def simulate_pending_order(
    *,
    setup: Mapping[str, Any],
    bars: Iterable[Mapping[str, Any]],
    cost_per_side: float,
) -> dict:
    """Simulate one already-qualified market or limit setup in chronological bars.

    cost_per_side is an explicit adverse price cost (spread/commission/slippage
    converted to quote-price units) charged on both entry and exit. It must be
    supplied by the caller; the simulator never invents broker costs.

    If SL and TP are both touched in one candle, SL is assumed first.
    If entry and SL are both touched in the entry candle, the trade is a loss.
    Orders have no arbitrary expiry: they remain pending until filled or the
    zone is invalidated before entry.
    """
    required = ("order_type", "entry", "stop", "target", "score", "checkpoint_time")
    missing = [k for k in required if setup.get(k) is None]
    if missing:
        raise ValueError(f"missing setup fields: {', '.join(missing)}")
    order_type = setup["order_type"]
    if order_type not in ("BUY_LIMIT", "SELL_LIMIT", "MARKET_BUY", "MARKET_SELL"):
        raise ValueError("unsupported order_type")
    entry = _price(setup["entry"], "entry")
    stop = _price(setup["stop"], "stop")
    target = _price(setup["target"], "target")
    cost = _price(cost_per_side, "cost_per_side")
    score = setup["score"]
    if isinstance(score, bool) or not isinstance(score, int) or score < 9 or score > 10:
        raise ValueError("only fully qualified PDF scores of 9 or 10 may be simulated")
    if cost < 0:
        raise ValueError("cost_per_side cannot be negative")

    is_market = order_type in ("MARKET_BUY", "MARKET_SELL")
    is_buy = order_type in ("BUY_LIMIT", "MARKET_BUY")
    if (is_buy and not stop < entry < target) or (not is_buy and not target < entry < stop):
        raise ValueError("entry, stop and target are not ordered for this direction")

    candles = _validate_bars(bars)
    checkpoint = str(setup["checkpoint_time"])
    candles = [b for b in candles if b["time"] > checkpoint]
    if not candles:
        return {"status": "NO_FORWARD_DATA", "score": score}

    filled = False
    entry_time = None
    raw_entry = None
    if is_market:
        # The confirmation candle has closed; use its close as the market entry.
        # Only subsequent candles are used to resolve stop/target.
        filled, entry_time, raw_entry = True, checkpoint, entry
    for bar in ([] if is_market else candles):
        # If price invalidates the distal edge before the limit is touched,
        # do not count a fill.
        # A candle opening beyond the distal stop means the zone was already
        # invalid before the pending limit could execute.
        gap_invalidated = bar["open"] <= stop if is_buy else bar["open"] >= stop
        if gap_invalidated:
            return {"status": "CANCELLED_ZONE_INVALIDATED", "score": score, "time": bar["time"]}
        touched = bar["low"] <= entry if is_buy else bar["high"] >= entry
        if touched:
            filled, entry_time, raw_entry = True, bar["time"], entry
            break
    if not filled:
        return {"status": "PENDING_UNFILLED", "score": score}

    # Adverse costs: buy entry higher / sell entry lower; exit adverse in
    # the opposite direction. Report net R against the actual net risk.
    effective_entry = raw_entry + cost if is_buy else raw_entry - cost
    effective_stop = stop - cost if is_buy else stop + cost
    effective_target = target - cost if is_buy else target + cost
    risk = effective_entry - effective_stop if is_buy else effective_stop - effective_entry
    if risk <= 0:
        return {"status": "COSTS_EXCEED_RISK", "score": score, "entry_time": entry_time}

    for bar in candles:
        if bar["time"] < entry_time:
            continue
        # A gap through the stop fills at the adverse opening price, not at
        # the stop level. This prevents OHLC replay from understating losses.
        gap_stop = bar["open"] <= stop if is_buy else bar["open"] >= stop
        stop_hit = bar["low"] <= stop if is_buy else bar["high"] >= stop
        target_hit = bar["high"] >= target if is_buy else bar["low"] <= target
        if gap_stop:
            raw_exit = bar["open"]
            exit_price = raw_exit - cost if is_buy else raw_exit + cost
            gross_r = (raw_exit - raw_entry) / (raw_entry - stop) if is_buy else (raw_entry - raw_exit) / (stop - raw_entry)
            net_r = (exit_price - effective_entry) / risk if is_buy else (effective_entry - exit_price) / risk
            return {
                "status": "LOSS", "score": score, "entry_time": entry_time,
                "exit_time": bar["time"], "entry": effective_entry,
                "exit": exit_price, "gross_r": gross_r, "net_r": net_r,
                "resolution": "stop_gap_adverse_open",
            }
        if stop_hit:  # conservative tie-break, including entry candle
            exit_price = effective_stop
            gross_r = -1.0
            net_r = (exit_price - effective_entry) / risk if is_buy else (effective_entry - exit_price) / risk
            return {
                "status": "LOSS", "score": score, "entry_time": entry_time,
                "exit_time": bar["time"], "entry": effective_entry,
                "exit": exit_price, "gross_r": gross_r, "net_r": net_r,
                "resolution": "stop_first_conservative",
            }
        if target_hit:
            exit_price = effective_target
            gross_r = (target - raw_entry) / (raw_entry - stop) if is_buy else (raw_entry - target) / (stop - raw_entry)
            net_r = (exit_price - effective_entry) / risk if is_buy else (effective_entry - exit_price) / risk
            return {
                "status": "WIN", "score": score, "entry_time": entry_time,
                "exit_time": bar["time"], "entry": effective_entry,
                "exit": exit_price, "gross_r": gross_r, "net_r": net_r,
                "resolution": "target",
            }
    return {
        "status": "OPEN_AT_END", "score": score, "entry_time": entry_time,
        "entry": effective_entry, "mark_to_market": candles[-1]["close"],
    }


def summarize_results(results: Iterable[Mapping[str, Any]]) -> dict:
    rows = list(results)
    closed = [r for r in rows if r.get("status") in ("WIN", "LOSS")]
    wins = sum(r["status"] == "WIN" for r in closed)
    losses = sum(r["status"] == "LOSS" for r in closed)
    net = [float(r["net_r"]) for r in closed]
    equity = peak = max_drawdown = 0.0
    for value in net:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
    gross_profit = sum(x for x in net if x > 0)
    gross_loss = -sum(x for x in net if x < 0)
    return {
        "setups": len(rows),
        "filled_trades": len([r for r in rows if r.get("status") in ("WIN", "LOSS", "OPEN_AT_END")]),
        "closed_trades": len(closed),
        "wins": wins,
        "losses": losses,
        "win_rate_pct": (100.0 * wins / len(closed)) if closed else None,
        "net_r": sum(net),
        "profit_factor": (gross_profit / gross_loss) if gross_loss else (None if not gross_profit else float("inf")),
        "max_drawdown_r": max_drawdown,
        "pending_unfilled": sum(r.get("status") == "PENDING_UNFILLED" for r in rows),
        "cancelled_invalidated": sum(r.get("status") == "CANCELLED_ZONE_INVALIDATED" for r in rows),
        "open_at_end": sum(r.get("status") == "OPEN_AT_END" for r in rows),
        "cost_model": "explicit adverse price cost per side; caller supplied",
        "ambiguous_candle_policy": "stop first",
    }
