"""Current-market live dry-run of the unchanged PDF strategy.

All six scoring criteria remain delegated to services.pdf_strategy_engine.
This module only orchestrates confirmation timing, signal readiness,
Telegram notifications, and persistent per-zone de-duplication.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Mapping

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
ENABLE_TELEGRAM_ALERTS = os.getenv("ENABLE_TELEGRAM_ALERTS", "false").strip().lower() == "true"
TELEGRAM_STATE_FILE = Path(os.getenv("PDF_LIVE_STATE_FILE", "pdf_live_state.json"))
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
        if not all(math.isfinite(bar[key]) for key in ("open", "high", "low", "close")):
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


def last_four_m15_start(bars: list[dict]) -> str:
    """Opening timestamp of the oldest candle in the latest four closed M15 bars."""
    ordered = sorted(bars, key=lambda bar: str(bar["time"]))
    if len(ordered) < 4:
        raise ValueError("four closed M15 candles are required for the confirmation window")
    return str(ordered[-4]["time"])


def zone_identifier(zone: Mapping) -> str:
    """Stable identity across repeated scans of the same detected zone."""
    identity = {
        "timeframe": zone.get("tf"),
        "direction": zone.get("direction"),
        "low": zone.get("low"),
        "high": zone.get("high"),
        "origin_start": zone.get("origin_start"),
        "origin_end": zone.get("origin_end") or zone.get("origin_start"),
    }
    encoded = json.dumps(identity, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def load_live_state(path: Path | None = None) -> dict:
    path = path or TELEGRAM_STATE_FILE
    if not path.exists():
        return {"version": 1, "zones": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read Telegram de-duplication state {path}: {exc}") from exc
    if not isinstance(state, dict) or not isinstance(state.get("zones"), dict):
        raise ValueError(f"Invalid Telegram de-duplication state format: {path}")
    state.setdefault("version", 1)
    return state


def save_live_state(state: dict, path: Path | None = None) -> None:
    path = path or TELEGRAM_STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def entry_ready(result: Mapping, confirmation: Mapping | None) -> bool:
    """Readiness gate only; all scoring and order planning stay in the PDF engine."""
    score = result.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return False
    if result.get("status") == "eligible":
        return 9 <= score <= 10 and result.get("order_type") in ("BUY_LIMIT", "SELL_LIMIT") \
            and all(result.get(key) is not None for key in ("entry", "stop", "target"))
    return (
        7 <= score <= 8
        and confirmation is not None
        and confirmation.get("confirmed") is True
        and result.get("order_type") in ("MARKET_BUY", "MARKET_SELL")
        and isinstance(result.get("execution_risk_reward"), (int, float))
        and not isinstance(result.get("execution_risk_reward"), bool)
        and result["execution_risk_reward"] >= 2.0
        and all(result.get(key) is not None for key in ("entry", "stop", "target"))
    )


def signal_state_for(result: Mapping, confirmation: Mapping | None) -> str | None:
    if entry_ready(result, confirmation):
        return "limit_sent" if result["order_type"] in ("BUY_LIMIT", "SELL_LIMIT") else "market_sent"
    score = result.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool) and 7 <= score <= 8:
        if not confirmation or confirmation.get("confirmed") is not True:
            return "monitor_sent"
    return None


def format_telegram_message(result: Mapping, confirmation: Mapping | None = None) -> str:
    zone = result.get("zone") or {}
    order_type = result.get("order_type")
    if order_type not in ("BUY_LIMIT", "SELL_LIMIT", "MARKET_BUY", "MARKET_SELL"):
        order_type = "مراقبة (تقييم 7–8/10)"
    targets = result.get("target_management") or {}
    levels = result.get("target_levels") or []
    def target_value(name: str, index: int):
        value = targets.get(name)
        if value is None and len(levels) > index:
            value = levels[index]
        return value if value is not None else "غير متاح"
    confirmation_type = (confirmation or {}).get("confirmation_type") or "لا يوجد"
    return "\n".join([
        "إشارة استراتيجية المناطق (PDF)",
        f"نوع الإشارة: {order_type}",
        f"الفريم: {result.get('timeframe', 'غير متاح')}",
        f"اتجاه المنطقة: {zone.get('direction', result.get('direction', 'غير متاح'))}",
        f"حدود المنطقة: {zone.get('low', 'غير متاح')} – {zone.get('high', 'غير متاح')}",
        f"التقييم: {result.get('score', 'غير متاح')}/10",
        f"شمعة التأكيد M15: {confirmation_type}",
        f"سعر الدخول: {result.get('entry', 'غير متاح')}",
        f"وقف الخسارة: {result.get('stop', 'غير متاح')}",
        f"TP1: {target_value('target_1', 0)}",
        f"TP2: {target_value('target_2', 1)}",
        f"TP3: {target_value('target_3', 2)}",
        f"نسبة العائد إلى المخاطرة الفعلية: {result.get('execution_risk_reward', result.get('risk_reward', 'غير متاح'))}",
    ])


def send_telegram_message(message: str) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are required when Telegram alerts are enabled")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(request, timeout=20) as response:
        body = json.loads(response.read().decode("utf-8"))
    if body.get("ok") is not True:
        raise RuntimeError(f"Telegram rejected the alert: {body}")


def notify_zone_once(zone: Mapping, result: Mapping, confirmation: Mapping | None,
                     state: dict, enabled: bool | None = None) -> bool:
    """Send at most one alert of the current state per stable zone identifier."""
    active = ENABLE_TELEGRAM_ALERTS if enabled is None else enabled
    if not active:
        return False
    status = signal_state_for(result, confirmation)
    if status is None:
        return False
    zone_id = zone_identifier(zone)
    previous = state["zones"].get(zone_id, {})
    if previous.get("status") == status:
        return False
    # Do not downgrade an already announced trade to a monitor notification.
    if previous.get("status") in ("limit_sent", "market_sent"):
        return False
    send_telegram_message(format_telegram_message(result, confirmation))
    state["zones"][zone_id] = {
        "status": status,
        "timeframe": zone.get("tf"),
        "direction": zone.get("direction"),
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    save_live_state(state)
    return True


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

    live_state = load_live_state()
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
        not_before_time = last_four_m15_start(bars_by_tf["M15"])
        confirmation = evaluate_m15_confirmation(
            bars_by_tf["M15"], item, not_before_time=not_before_time
        )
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
        result["confirmation_not_before_time"] = not_before_time
        result["entry_ready"] = entry_ready(result, confirmation)
        result["signal_state"] = signal_state_for(result, confirmation)
        if ENABLE_TELEGRAM_ALERTS:
            notify_zone_once(item, result, confirmation, live_state)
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
        "visual_review_agreements": sum(len(values) for values in candidates_by_tf.values()),
        "scored_candidates_9_plus": sum(1 for result in results if result.get("status") == "eligible" and (result.get("score") or 0) >= 9),
        "entry_ready_candidates": sum(1 for result in results if result.get("entry_ready") is True),
        "telegram_alerts_enabled": ENABLE_TELEGRAM_ALERTS,
        "telegram_state_file": str(TELEGRAM_STATE_FILE),
        "results": results,
        "mode": "LIVE_MARKET_ANALYSIS_WITH_OPTIONAL_TELEGRAM_ALERTS_NO_BROKER_EXECUTION",
        "warning": "Signals are notifications only; this script does not place broker orders.",
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, ensure_ascii=False, indent=2))
    print("Detailed candidate decisions saved to pdf_live_dry_run/summary.json")


if __name__ == "__main__":
    main()
