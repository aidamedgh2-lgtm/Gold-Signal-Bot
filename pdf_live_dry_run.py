"""Current-market dry-run of the original PDF strategy.

Fetches closed candles, obtains visual zone observations and a second-pass AI
review, then delegates all scoring to pdf_strategy_engine. The review may use
a distinct configured model; the report states whether it does. No orders
or Telegram trade alerts.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

from services.chart_detector import detect_visual_zones
from strategy_fidelity import compare_mtf_tolerance_variants
from services.second_pass_review import assess_candidate_second_pass
from services.pdf_strategy_engine import evaluate_pdf_candidate
from services.m15_confirmation import evaluate_m15_confirmation
from services.pdf_target_selection import choose_prior_opposing_destination
from services.vision_provider import provider_usage

API = "https://api.twelvedata.com/time_series"
SYMBOL = os.getenv("GOLD_SYMBOL", "XAU/USD")
MODEL = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
REVIEW_MODEL = os.getenv("GEMINI_VISION_REVIEW_MODEL", MODEL).strip()
OPENROUTER_MODEL = os.getenv("OPENROUTER_VISION_MODEL", "openrouter/free")
MTF_TOLERANCE_ALPHA = float(os.getenv("MTF_TOLERANCE_ALPHA", "0.0"))
MTF_TOLERANCE_METHOD = os.getenv("MTF_TOLERANCE_METHOD", "mean").strip().lower()
TIMEFRAMES = [
    ("1month", "MN1"), ("1week", "W1"), ("1day", "D1"),
    ("4h", "H4"), ("1h", "H1"), ("15min", "M15"),
]
OUTPUTSIZE = 260
OUT = Path("pdf_live_dry_run")
API_KEY = os.getenv("TWELVEDATA_API_KEY", "").strip()
AI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
OPENROUTER_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()


def fetch_closed(interval: str) -> list[dict]:
    if not API_KEY:
        raise RuntimeError("TWELVEDATA_API_KEY is missing")
    params = urllib.parse.urlencode({
        "symbol": SYMBOL, "interval": interval, "outputsize": OUTPUTSIZE,
        "timezone": "UTC", "apikey": API_KEY, "format": "JSON",
    })
    req = urllib.request.Request(API + "?" + params, headers={"User-Agent": "Gold-SD-PDF/1.0"})
    with urllib.request.urlopen(req, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if "values" not in payload:
        raise RuntimeError(f"Twelve Data error for {interval}: {payload.get('message', payload)}")
    bars = []
    for row in payload["values"]:
        bar = {"time": row["datetime"]}
        for key in ("open", "high", "low", "close"):
            bar[key] = float(row[key])
        if not all(math.isfinite(bar[key]) for key in ("open","high","low","close")):
            raise ValueError(f"Non-finite OHLC in {interval} at {bar['time']}")
        if not (bar["low"] <= min(bar["open"], bar["close"]) <=
                max(bar["open"], bar["close"]) <= bar["high"]):
            raise ValueError(f"Invalid OHLC in {interval} at {bar['time']}")
        bars.append(bar)
    bars.sort(key=lambda item: item["time"])
    # The newest API candle may still be forming; always discard it.
    if len(bars) > 1:
        bars.pop()
    if len(bars) < 30:
        raise RuntimeError(f"Insufficient closed bars for {interval}: {len(bars)}")
    return bars


def _atr14_before(bars: list[dict], end_time: str) -> float | None:
    prior = [bar for bar in bars if str(bar["time"]) < str(end_time)][-15:]
    if len(prior) < 15:
        return None
    true_ranges = []
    previous_close = None
    for bar in prior:
        high, low, close = bar["high"], bar["low"], bar["close"]
        tr = high-low if previous_close is None else max(high-low, abs(high-previous_close), abs(low-previous_close))
        true_ranges.append(tr)
        previous_close = close
    return sum(true_ranges[-14:]) / 14


def main() -> None:
    if not AI_KEY and not OPENROUTER_KEY:
        raise SystemExit("Configure GEMINI_API_KEY or OPENROUTER_API_KEY")
    bars_by_tf = {}
    for interval, tf in TIMEFRAMES:
        bars_by_tf[tf] = fetch_closed(interval)
        time.sleep(8.5)

    raw = []
    for _interval, tf in TIMEFRAMES:
        zones = detect_visual_zones(
            bars_by_tf[tf][-180:], tf, AI_KEY or None, MODEL,
            openrouter_api_key=OPENROUTER_KEY or None, openrouter_model=OPENROUTER_MODEL,
        )
        for zone in zones:
            raw.append({**zone, "tf": tf, "created": zone["origin_start"], "status": "DETECTED"})
        time.sleep(3)

    reviewed = []
    for item in raw:
        tf = item["tf"]
        # Review the same closed-candle window used for detection.
        review = assess_candidate_second_pass(
            bars_by_tf[tf][-180:], item,
            gemini_api_key=AI_KEY or None, gemini_model=REVIEW_MODEL,
            openrouter_api_key=OPENROUTER_KEY or None,
            openrouter_model=OPENROUTER_MODEL,
        )
        agrees = (
            review.get("review_independent") is True
            and review["departure"] == item["departure"]
            and review["zone_readability"] == "clear"
            and review.get("zone_boundary_agreement") == "agree"
        )
        reviewed.append({
            **item, "status": "VISUAL_REVIEW_AGREED" if agrees else "REVIEW_DISAGREES",
            "review": review,
        })
        time.sleep(3)

    candidates_by_tf = {}
    for item in reviewed:
        if item["status"] == "VISUAL_REVIEW_AGREED":
            candidates_by_tf.setdefault(item["tf"], []).append(item)

    tick_raw = os.getenv("GOLD_TICK_SIZE", "").strip()
    tick_size = float(tick_raw) if tick_raw else None
    cost_raw = os.getenv("PDF_COST_PER_SIDE", "").strip()
    cost_per_side = float(cost_raw) if cost_raw else None
    if tick_size is not None and (not math.isfinite(tick_size) or tick_size <= 0):
        raise SystemExit("GOLD_TICK_SIZE must be finite and positive")
    if cost_per_side is not None and (not math.isfinite(cost_per_side) or cost_per_side < 0):
        raise SystemExit("PDF_COST_PER_SIDE must be finite and non-negative")
    results = []
    for item in reviewed:
        if item["status"] != "VISUAL_REVIEW_AGREED":
            results.append({
                "status": "incomplete", "reason": "second_pass_visual_review_not_agreed",
                "timeframe": item["tf"], "zone": item,
            })
            continue
        opposing = choose_prior_opposing_destination(
            item, [x for x in reviewed if x["status"] == "VISUAL_REVIEW_AGREED"], bars_by_tf
        )
        confirmation = evaluate_m15_confirmation(bars_by_tf["M15"], item)
        atr = _atr14_before(bars_by_tf["M15"], confirmation.get("candle_time", "")) if confirmation.get("confirmed") else None
        buffers = [float(v) for v in (tick_size, cost_per_side, atr * 0.1 if atr else None) if v is not None and float(v) > 0]
        stop_buffer = max(buffers) if buffers else None
        result = evaluate_pdf_candidate(
            zone=item, visual_review=item["review"], timeframe=item["tf"],
            bars_by_timeframe=bars_by_tf,
            candidates_by_timeframe=candidates_by_tf,
            opposing_zone=opposing, tick_size=tick_size,
            confirmation=confirmation, stop_buffer=stop_buffer,
            mtf_tolerance_alpha=MTF_TOLERANCE_ALPHA,
            mtf_tolerance_method=MTF_TOLERANCE_METHOD,
        )
        result["mtf_tolerance_calibration"] = compare_mtf_tolerance_variants(
            item["tf"], item, candidates_by_tf
        )
        result["m15_confirmation"] = confirmation
        result["entry_ready"] = bool(
            result.get("status") == "eligible"
            and result.get("score") is not None
            and result["score"] >= 9
            and confirmation.get("confirmed") is True
            and result.get("entry") is not None
            and result.get("stop") is not None
            and result.get("target") is not None
        )
        results.append(result)

    OUT.mkdir(exist_ok=True)
    summary = {
        "symbol": SYMBOL,
        "provider": "Twelve Data closed candles",
        "vision_model": MODEL,
        "review_model": REVIEW_MODEL,
        "review_policy": "different_provider_required_no_same_provider_fallback",
        "gemini_review_fallback_model": REVIEW_MODEL,
        "openrouter_model": OPENROUTER_MODEL,
        "vision_provider_usage": provider_usage(),
        "timeframes": [tf for _, tf in TIMEFRAMES],
        "mtf_tolerance_alpha": MTF_TOLERANCE_ALPHA,
        "mtf_tolerance_method": MTF_TOLERANCE_METHOD,
        "mtf_tolerance_production_default": "zero_until_historical_calibration_is_authorized",
        "closed_bars_per_timeframe": {tf: len(bars) for tf, bars in bars_by_tf.items()},
        "tick_size_configured": tick_size is not None,
        "cost_per_side_configured": cost_per_side is not None,
        "visual_candidates": len(raw),
        "visual_review_agreements": len(candidates_by_tf.get("MN1", [])) +
            len(candidates_by_tf.get("W1", [])) + len(candidates_by_tf.get("D1", [])) +
            len(candidates_by_tf.get("H4", [])) + len(candidates_by_tf.get("H1", [])) +
            len(candidates_by_tf.get("M15", [])),
        "scored_candidates_9_plus": sum(1 for result in results if result.get("status") == "eligible" and (result.get("score") or 0) >= 9),
        "entry_ready_candidates": sum(1 for result in results if result.get("entry_ready") is True),
        "results": results,
        "mode": "DRY_RUN_NO_TELEGRAM_NO_BROKER_EXECUTION",
        "warning": "Current-market dry-run only; not a historical profitability backtest.",
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, ensure_ascii=False, indent=2))
    print("Detailed candidate decisions saved to pdf_live_dry_run/summary.json")


if __name__ == "__main__":
    main()
