"""Conservative OHLC execution simulator for PDF-qualified staged trades.

This module simulates only setups that have already passed the PDF rubric.
No broker execution or partial-position sizing is assumed.
"""
from __future__ import annotations
from math import isfinite
from typing import Any, Iterable, Mapping


def _price(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(float(value)):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def _validate_bars(bars: Iterable[Mapping[str, Any]]) -> list[dict]:
    result, previous = [], None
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


def _result(status, score, entry_time, exit_time, effective_entry, exit_price,
            raw_entry, original_stop, is_buy, cost, resolution, target_index=None):
    risk = (effective_entry - (original_stop - cost)) if is_buy else ((original_stop + cost) - effective_entry)
    net_r = ((exit_price - effective_entry) if is_buy else (effective_entry - exit_price)) / risk
    gross_r = ((exit_price + cost - raw_entry) if is_buy else (raw_entry - (exit_price - cost))) / (raw_entry-original_stop if is_buy else original_stop-raw_entry)
    return {"status": status, "score": score, "entry_time": entry_time,
            "exit_time": exit_time, "entry": effective_entry, "exit": exit_price,
            "gross_r": gross_r, "net_r": net_r, "resolution": resolution,
            "target_index": target_index}


def simulate_pending_order(*, setup: Mapping[str, Any],
                           bars: Iterable[Mapping[str, Any]],
                           cost_per_side: float) -> dict:
    """Simulate market/limit entry and optional staged target management.

    For staged trades the first target is a milestone: after it is reached,
    move stop to the original entry. The remaining position exits at the
    farthest evidenced target. No partial exits are assumed because the PDF
    does not specify position-allocation percentages. If a candle touches
    stop and target, stop is first. A target-1 and final-target touch in the
    same candle only records target 1; final target can close on a later bar.
    """
    required = ("order_type", "entry", "stop", "target", "score", "checkpoint_time")
    missing = [k for k in required if setup.get(k) is None]
    if missing:
        raise ValueError(f"missing setup fields: {', '.join(missing)}")
    order_type = setup["order_type"]
    if order_type not in ("BUY_LIMIT", "SELL_LIMIT", "MARKET_BUY", "MARKET_SELL"):
        raise ValueError("unsupported order_type")
    entry, stop, target = (_price(setup[k], k) for k in ("entry", "stop", "target"))
    cost, score = _price(cost_per_side, "cost_per_side"), setup["score"]
    if isinstance(score, bool) or not isinstance(score, int) or not 7 <= score <= 10:
        raise ValueError("only PDF scores of 7 through 10 may be simulated")
    if score >= 9 and order_type not in ("BUY_LIMIT", "SELL_LIMIT"):
        confirmation = setup.get("m15_confirmation") or {}
        m15_market_entry_allowed = (
            setup.get("require_m15_for_all_setups") is True
            and order_type in ("MARKET_BUY", "MARKET_SELL")
            and confirmation.get("confirmed") is True
            and confirmation.get("direction") == ("BUY" if order_type == "MARKET_BUY" else "SELL")
            and setup.get("entry_rule") == "first_valid_closed_m15_confirmation_close_next_candle"
            and confirmation.get("confirmation_close") is not None
            and abs(float(confirmation["confirmation_close"]) - entry) < 1e-9
        )
        if not m15_market_entry_allowed:
            raise ValueError("scores 9-10 require proximal-edge Limit orders unless the explicit M15 safety gate and a matching closed confirmation are present")
    if 7 <= score <= 8 and order_type not in ("MARKET_BUY", "MARKET_SELL"):
        raise ValueError("scores 7-8 require confirmation-close market entry")
    if cost < 0:
        raise ValueError("cost_per_side cannot be negative")
    is_buy = order_type in ("BUY_LIMIT", "MARKET_BUY")
    if (is_buy and not stop < entry < target) or (not is_buy and not target < entry < stop):
        raise ValueError("entry, stop and target are not ordered for this direction")

    raw_levels = setup.get("target_levels")
    if raw_levels is None:
        levels = [target]
    else:
        if not isinstance(raw_levels, (list, tuple)) or not raw_levels:
            raise ValueError("target_levels must be a non-empty sequence")
        levels = [_price(x, "target_levels[]") for x in raw_levels]
        if is_buy and (levels != sorted(set(levels)) or levels[-1] != target or any(x <= entry for x in levels)):
            raise ValueError("BUY target_levels must be unique ascending prices ending at target")
        if not is_buy and (levels != sorted(set(levels), reverse=True) or levels[-1] != target or any(x >= entry for x in levels)):
            raise ValueError("SELL target_levels must be unique descending prices ending at target")
    staged = len(levels) > 1
    is_market = order_type in ("MARKET_BUY", "MARKET_SELL")
    # Market entry is at the M15 close boundary, which is also the next
    # candle's open timestamp. Include that candle; pending orders begin
    # strictly after their evaluation checkpoint.
    boundary = str(setup["checkpoint_time"])
    forward_raw = [
        dict(bar) for bar in bars
        if bar.get("time") is not None
        and (str(bar["time"]) >= boundary if is_market else str(bar["time"]) > boundary)
    ]
    candles = _validate_bars(forward_raw)
    if not candles:
        return {"status": "NO_FORWARD_DATA", "score": score}

    filled, entry_time, raw_entry = False, None, None
    if is_market:
        filled, entry_time, raw_entry = True, str(setup["checkpoint_time"]), entry
    else:
        for bar in candles:
            invalid = bar["open"] <= stop if is_buy else bar["open"] >= stop
            if invalid:
                return {"status": "CANCELLED_ZONE_INVALIDATED", "score": score, "time": bar["time"]}
            if (bar["low"] <= entry if is_buy else bar["high"] >= entry):
                filled, entry_time, raw_entry = True, bar["time"], entry
                break
    if not filled:
        return {"status": "PENDING_UNFILLED", "score": score}

    effective_entry = raw_entry + cost if is_buy else raw_entry - cost
    effective_stop = stop - cost if is_buy else stop + cost
    risk = effective_entry - effective_stop if is_buy else effective_stop - effective_entry
    if risk <= 0:
        return {"status": "COSTS_EXCEED_RISK", "score": score, "entry_time": entry_time}

    first_target = levels[0]
    final_target = levels[-1]
    target1_hit = False
    active_stop = stop
    target1_time = None
    for bar in candles:
        if bar["time"] < entry_time:
            continue
        # Original stop (or moved-to-entry stop) always wins ambiguous OHLC bars.
        gap_stop = bar["open"] <= active_stop if is_buy else bar["open"] >= active_stop
        stop_hit = bar["low"] <= active_stop if is_buy else bar["high"] >= active_stop
        if gap_stop or stop_hit:
            raw_exit = bar["open"] if gap_stop else active_stop
            exit_price = raw_exit - cost if is_buy else raw_exit + cost
            resolution = "stop_gap_adverse_open" if gap_stop else (
                "breakeven_stop_after_target_1" if target1_hit else "stop_first_conservative")
            return _result("LOSS", score, entry_time, bar["time"], effective_entry,
                           exit_price, raw_entry, stop, is_buy, cost, resolution,
                           target_index=1 if target1_hit else 0)
        target_hit = bar["high"] >= (final_target if target1_hit else first_target) if is_buy else bar["low"] <= (final_target if target1_hit else first_target)
        if target_hit:
            if not target1_hit and staged:
                target1_hit, target1_time = True, bar["time"]
                active_stop = raw_entry
                # Intrabar ordering after target 1 is unknown; do not also
                # award final target or trigger the newly moved stop here.
                continue
            raw_exit = final_target
            exit_price = raw_exit - cost if is_buy else raw_exit + cost
            return _result("WIN", score, entry_time, bar["time"], effective_entry,
                           exit_price, raw_entry, stop, is_buy, cost, "final_target",
                           target_index=len(levels))
    return {"status": "OPEN_AT_END", "score": score, "entry_time": entry_time,
            "entry": effective_entry, "mark_to_market": candles[-1]["close"],
            "target_1_hit": target1_hit, "target_1_time": target1_time,
            "stop_moved_to_entry": target1_hit}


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
        max_drawdown = max(max_drawdown, peak-equity)
    gross_profit = sum(x for x in net if x > 0)
    gross_loss = -sum(x for x in net if x < 0)
    return {"setups": len(rows),
            "filled_trades": sum(r.get("status") in ("WIN","LOSS","OPEN_AT_END") for r in rows),
            "closed_trades": len(closed), "wins": wins, "losses": losses,
            "win_rate_pct": 100.0*wins/len(closed) if closed else None,
            "net_r": sum(net),
            "profit_factor": gross_profit/gross_loss if gross_loss else (None if not gross_profit else float("inf")),
            "max_drawdown_r": max_drawdown,
            "pending_unfilled": sum(r.get("status")=="PENDING_UNFILLED" for r in rows),
            "cancelled_invalidated": sum(r.get("status")=="CANCELLED_ZONE_INVALIDATED" for r in rows),
            "open_at_end": sum(r.get("status")=="OPEN_AT_END" for r in rows),
            "cost_model": "explicit adverse price cost per side; caller supplied",
            "ambiguous_candle_policy": "stop first"}
