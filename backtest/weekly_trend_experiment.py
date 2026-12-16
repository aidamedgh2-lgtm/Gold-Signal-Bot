"""Exploratory weekly-structure alignment study for visual replay candidates.

Uses only candles closed by each checkpoint to classify weekly structure.
Reports gross post-M15-confirmation movement at 1h/4h/24h horizons; it is
not a broker P/L backtest and does not alter trade eligibility.
"""
import datetime as dt
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.twelvedata.com/time_series"
KEY = os.environ.get("TWELVEDATA_API_KEY", "").strip()
SYMBOL = "XAU/USD"
OUT = Path("visual_replay_results")
UTC = dt.timezone.utc


def stamp(value):
    parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def weekly_close(bar):
    return stamp(bar["time"]) + dt.timedelta(days=7)


def fetch_bars(interval, start, end, outputsize=5000):
    collected = {}
    cursor = end
    while cursor > start:
        params = urllib.parse.urlencode({
            "symbol": SYMBOL, "interval": interval, "outputsize": outputsize,
            "timezone": "UTC", "order": "desc",
            "end_date": cursor.strftime("%Y-%m-%d %H:%M:%S"),
            "apikey": KEY, "format": "JSON",
        })
        req = urllib.request.Request(API + "?" + params, headers={"User-Agent": "Gold-Trend-Experiment/1.0"})
        with urllib.request.urlopen(req, timeout=45) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict) or "values" not in payload:
            raise RuntimeError(f"{interval}: {payload.get('message', 'invalid response')}")
        values = payload["values"]
        if not values:
            break
        parsed = []
        for item in values:
            bar = {"time": item["datetime"]}
            for key in ("open", "high", "low", "close"):
                bar[key] = float(item[key])
            t = stamp(bar["time"])
            if start <= t <= end:
                collected[bar["time"]] = bar
            parsed.append(t)
        oldest = min(parsed)
        if oldest <= start or len(values) < outputsize:
            break
        next_cursor = oldest - dt.timedelta(seconds=1)
        if next_cursor >= cursor:
            raise RuntimeError(f"{interval}: pagination stalled")
        cursor = next_cursor
        time.sleep(8.5)
    return [collected[k] for k in sorted(collected)]


def confirmed_pivots(bars, checkpoint, side, wing=2):
    """Fractal pivots; pivot is usable only after two right-side bars close."""
    eligible = [b for b in bars if weekly_close(b) <= checkpoint]
    pivots = []
    for i in range(wing, len(eligible) - wing):
        value = float(eligible[i][side])
        neighbors = eligible[i-wing:i] + eligible[i+1:i+wing+1]
        vals = [float(b[side]) for b in neighbors]
        is_pivot = value > max(vals) if side == "high" else value < min(vals)
        if is_pivot:
            pivots.append((stamp(eligible[i]["time"]), value))
    return pivots


def classify_weekly_structure(bars, checkpoint, wing=2):
    highs = confirmed_pivots(bars, checkpoint, "high", wing)
    lows = confirmed_pivots(bars, checkpoint, "low", wing)
    if len(highs) < 2 or len(lows) < 2:
        return {"trend": "unknown", "swing_highs": len(highs), "swing_lows": len(lows)}
    lower_highs = highs[-1][1] < highs[-2][1]
    lower_lows = lows[-1][1] < lows[-2][1]
    higher_highs = highs[-1][1] > highs[-2][1]
    higher_lows = lows[-1][1] > lows[-2][1]
    trend = "bearish" if lower_highs and lower_lows else (
        "bullish" if higher_highs and higher_lows else "range_or_mixed"
    )
    return {"trend": trend, "swing_highs": len(highs), "swing_lows": len(lows),
            "last_two_highs": [x[1] for x in highs[-2:]],
            "last_two_lows": [x[1] for x in lows[-2:]]}


def alignment_bucket(zone_direction, weekly_trend):
    if weekly_trend not in ("bullish", "bearish"):
        return "neutral_or_unknown"
    zone_bias = "bullish" if zone_direction == "DEMAND" else "bearish"
    return "aligned" if zone_bias == weekly_trend else "countertrend"


def forward_metrics(bars, confirmation_time, direction, horizons=(4, 16, 96)):
    confirmation = stamp(confirmation_time)
    confirmation_bar = next((b for b in bars if stamp(b["time"]) == confirmation), None)
    future = [b for b in bars if stamp(b["time"]) > confirmation]
    result = {}
    sign = 1 if direction == "DEMAND" else -1
    for count in horizons:
        sample = future[:count]
        if confirmation_bar is None or len(sample) < count:
            result[f"{count}_bars"] = None
            continue
        entry = float(confirmation_bar["close"])
        last_close = float(sample[-1]["close"])
        signed_close = (last_close - entry) * sign
        favorable = max((float(b["high"]) - entry) * sign if sign > 0
                        else (entry - float(b["low"])) for b in sample)
        adverse = max((entry - float(b["low"])) if sign > 0
                      else (float(b["high"]) - entry) for b in sample)
        result[f"{count}_bars"] = {
            "signed_close_move": round(signed_close, 5),
            "mfe": round(favorable, 5), "mae": round(adverse, 5),
            "positive_close": signed_close > 0,
        }
    return result


def main():
    if not KEY:
        raise SystemExit("Missing TWELVEDATA_API_KEY")
    replay = json.loads((OUT / "replay.json").read_text(encoding="utf-8"))
    execution = json.loads((OUT / "execution.json").read_text(encoding="utf-8"))
    outcomes = execution.get("setups", [])
    outcome_index = {}
    for item in outcomes:
        key = (item.get("checkpoint"), item.get("timeframe"), item.get("origin_start"),
               item.get("direction"), float(item.get("zone_low", 0)), float(item.get("zone_high", 0)))
        outcome_index[key] = item

    points = [stamp(row["time_utc"]) for row in replay if row.get("time_utc")]
    if not points:
        raise SystemExit("No replay checkpoints found")
    start = min(points) - dt.timedelta(days=800)
    end = max(points) + dt.timedelta(days=2)
    weekly = fetch_bars("1week", start, max(points))
    m15 = fetch_bars("15min", min(points), end)
    rows = []
    for row in replay:
        if row.get("status") != "VISUAL_REVIEW_AGREED" or row.get("direction") not in ("DEMAND", "SUPPLY"):
            continue
        checkpoint = stamp(row["time_utc"])
        structure = classify_weekly_structure(weekly, checkpoint)
        bucket = alignment_bucket(row["direction"], structure["trend"])
        key = (row.get("checkpoint"), row.get("tf"), row.get("origin_start"),
               row.get("direction"), float(row.get("low", 0)), float(row.get("high", 0)))
        outcome = outcome_index.get(key, {})
        confirmation = outcome.get("m15_confirmation") or {}
        metrics = None
        if confirmation.get("confirmed") and confirmation.get("candle_time"):
            metrics = forward_metrics(m15, confirmation["candle_time"], row["direction"])
        rows.append({
            "checkpoint": row.get("checkpoint"), "time_utc": row.get("time_utc"),
            "timeframe": row.get("tf"), "direction": row.get("direction"),
            "weekly_trend": structure["trend"], "alignment": bucket,
            "swing_highs_available": structure["swing_highs"],
            "swing_lows_available": structure["swing_lows"],
            "m15_confirmed": bool(confirmation.get("confirmed")),
            "confirmation_time": confirmation.get("candle_time"),
            "forward_gross_metrics": metrics,
        })

    summary = {}
    for bucket in ("aligned", "countertrend", "neutral_or_unknown"):
        group = [r for r in rows if r["alignment"] == bucket]
        confirmed = [r for r in group if r["m15_confirmed"]]
        metrics = {}
        for horizon in ("4_bars", "16_bars", "96_bars"):
            values = [r["forward_gross_metrics"][horizon] for r in confirmed
                      if r["forward_gross_metrics"] and r["forward_gross_metrics"].get(horizon)]
            metrics[horizon] = {
                "n": len(values),
                "positive_close_rate": round(sum(v["positive_close"] for v in values) / len(values), 4) if values else None,
                "mean_signed_close_move": round(sum(v["signed_close_move"] for v in values) / len(values), 5) if values else None,
                "mean_mfe": round(sum(v["mfe"] for v in values) / len(values), 5) if values else None,
                "mean_mae": round(sum(v["mae"] for v in values) / len(values), 5) if values else None,
            }
        summary[bucket] = {
            "candidates": len(group),
            "m15_confirmed": len(confirmed),
            "confirmation_rate": round(len(confirmed) / len(group), 4) if group else None,
            "gross_forward_metrics": metrics,
        }

    report = {
        "method": "W1 confirmed 2-left/2-right fractal swing structure; last two confirmed highs and lows must both descend/ascend",
        "horizons": {"4_bars": "1 hour", "16_bars": "4 hours", "96_bars": "24 hours"},
        "summary": summary, "candidates": rows,
        "limitations": [
            "Twelve Data XAU/USD reference feed, not HFM XAUUSDc execution prices.",
            "Gross directional price movement only; no spread, commission, slippage, stop/target or net P/L.",
            "Fractal 2-bar confirmation is an experimental operational definition, not a rule stated verbatim by the course.",
            "Small checkpoint/candidate sample; results are descriptive, not statistically conclusive.",
            "Forward horizons start at the first open after the M15 confirmation candle; they are not a simulated executable fill."
        ],
    }
    (OUT / "weekly_trend_experiment.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"summary": summary, "candidate_count": len(rows)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
