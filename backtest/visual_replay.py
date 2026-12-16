"""Chronological PDF-strategy visual review.

This is a visual candidate-detection/review replay, NOT a P/L backtest.
Unknown criteria remain unknown; this program never emits trade orders.
"""
import csv
import datetime as dt
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from services.chart_detector import detect_visual_zones
from services.second_pass_review import assess_candidate_second_pass, unavailable_review
from services.vision_review import assess_candidate, render_candidate_chart
from services.gemini_http import request_usage
from services.vision_provider import provider_usage
from backtest.pdf_replay_execution import (
    evaluate_replay_checkpoint, summarize_replay_execution,
    deduplicate_zone_candidates,
)
# MTF/visit diagnostics are emitted in replay artifacts without changing scoring rules.
from strategy_fidelity import (
    matching_lower_timeframes, count_zone_visits, trace_zone_visits, diagnose_mtf_candidate_pairs,
    duration_points_by_timeframe, score_six_criteria,
    compare_mtf_tolerance_variants,
)

API = "https://api.twelvedata.com/time_series"
KEY = os.environ.get("TWELVEDATA_API_KEY", "").strip()
AI = os.environ.get("GEMINI_API_KEY", "").strip()
OPENROUTER_AI = os.environ.get("OPENROUTER_API_KEY", "").strip()
GROQ_AI = os.environ.get("GROQ_API_KEY", "").strip()
MODEL = os.environ.get("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
REVIEW_MODEL = os.environ.get("GEMINI_VISION_REVIEW_MODEL", MODEL)
OPENROUTER_MODEL = os.environ.get("OPENROUTER_VISION_MODEL", "nvidia/nemotron-3.5-super-vl:free")
# Dedicated independent reviewer model, separate from the detector model.
OPENROUTER_REVIEW_MODEL = os.environ.get("OPENROUTER_VISION_REVIEW_MODEL", "google/gemma-3-27b-it:free")
GEMINI_LAST_RESORT_MODEL = os.environ.get("GEMINI_VISION_LAST_RESORT_MODEL", "gemini-3.5-flash").strip()
MTF_TOLERANCE_ALPHA = float(os.environ.get("MTF_TOLERANCE_ALPHA", "0.0"))
MTF_TOLERANCE_METHOD = os.environ.get("MTF_TOLERANCE_METHOD", "mean").strip().lower()
SYMBOL = "XAU/USD"
# PDF hierarchy: largest to smallest. These are all required for the MTF audit.
TFS = [
    ("1month", "MN1", dt.timedelta(days=32)),
    ("1week", "W1", dt.timedelta(days=7)),
    ("1day", "D1", dt.timedelta(days=1)),
    ("4h", "H4", dt.timedelta(hours=4)),
    ("1h", "H1", dt.timedelta(hours=1)),
    ("15min", "M15", dt.timedelta(minutes=15)),
]
# Extra pre-window context is needed to avoid beginning a 90-day replay
# without the higher-timeframe history required by the PDF.
CONTEXT_DAYS = {
    "MN1": 760, "W1": 220, "D1": 35, "H4": 12, "H1": 3, "M15": 3,
}
OUT = Path("visual_replay_results")
PAGE_SIZE = 5000
MAX_PAGES = 30


def _replay_log(message):
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    print(f"[visual_replay] {stamp} {message}", flush=True)


def _replay_step_done(stage, started, **details):
    elapsed = time.monotonic() - started
    suffix = " ".join(f"{key}={value}" for key, value in details.items())
    _replay_log(f"END {stage} elapsed_seconds={elapsed:.3f}" + (f" {suffix}" if suffix else ""))


def parse_utc(value):
    stamp = dt.datetime.fromisoformat(value)
    return stamp.replace(tzinfo=dt.timezone.utc) if stamp.tzinfo is None else stamp.astimezone(dt.timezone.utc)


def classify_visual_review(zone, review):
    """Separate zone geometry acceptance from agreement on departure scoring."""
    detector_provider = str(zone.get("detector_provider") or "").strip().lower()
    reviewer_provider = str(review.get("vision_provider") or "").strip().lower()
    same_provider_distinct_model = (
        review.get("review_independence_type") == "different_model_same_provider"
        and detector_provider == "gemini"
        and reviewer_provider == "gemini"
        and bool(zone.get("detector_model"))
        and bool(review.get("vision_model"))
        and review.get("vision_model") != zone.get("detector_model")
    )
    independent = (
        review.get("review_independent") is True
        and reviewer_provider not in ("", "unknown", "unavailable")
        and detector_provider in ("gemini", "openrouter")
        and (reviewer_provider != detector_provider or same_provider_distinct_model)
    )
    if not independent:
        return "REVIEW_UNAVAILABLE"

    geometry_agrees = (
        review.get("zone_readability") == "clear"
        and review.get("zone_boundary_agreement") == "agree"
    )
    if not geometry_agrees:
        return "REVIEW_DISAGREES"

    directional = {"sharp", "diagonal"}
    detector_departure = zone.get("departure")
    reviewer_departure = review.get("departure")
    if detector_departure not in directional or reviewer_departure not in directional:
        return "REVIEW_DISAGREES"
    if detector_departure != reviewer_departure:
        # Keep the zone as a geometric candidate, but do not choose a departure score.
        return "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED"
    return "VISUAL_REVIEW_AGREED"


def parse_require_independent_review():
    """Parse the explicit replay policy; single-model mode is historical-only."""
    raw = os.getenv("REQUIRE_INDEPENDENT_REVIEW", "true").strip().lower()
    if raw not in ("1", "true", "yes", "0", "false", "no"):
        raise SystemExit("REQUIRE_INDEPENDENT_REVIEW must be a boolean")
    required = raw in ("1", "true", "yes")
    run_mode = os.getenv("REPLAY_RUN_MODE", "historical").strip().lower()
    if not required and run_mode != "historical":
        raise SystemExit(
            "REQUIRE_INDEPENDENT_REVIEW=false is supported only for historical runs"
        )
    return required


def parse_require_m15_for_all_setups():
    """Parse the opt-in M15 safety gate; disabled by default for PDF fidelity."""
    raw = os.getenv("REQUIRE_M15_FOR_ALL_SETUPS", "false").strip().lower()
    if raw not in ("1", "true", "yes", "0", "false", "no"):
        raise SystemExit("REQUIRE_M15_FOR_ALL_SETUPS must be a boolean")
    return raw in ("1", "true", "yes")


def build_single_model_review(candidate):
    """Use only evidence returned by the primary detector; never fabricate unknowns."""
    approach = candidate.get("approach", "uncertain")
    approach_evidence = str(candidate.get("approach_evidence") or "").strip()
    if approach not in ("fast", "diagonal", "sideways") or not approach_evidence:
        approach = "uncertain"
        approach_evidence = ""
        approach_unknown = (
            "The primary detector did not provide sufficient evidence to classify "
            "the completed return path; criterion 6 remains unknown."
        )
    else:
        approach_unknown = ""
    departure = candidate.get("departure")
    departure_evidence = str(candidate.get("evidence") or "")
    criteria = {
        "departure": 2 if departure == "sharp" else 1 if departure == "diagonal" else None,
        "approach": 1 if approach == "fast" else 0 if approach in ("diagonal", "sideways") else None,
    }
    criterion_evidence = {
        "departure": departure_evidence,
        "approach": approach_evidence,
    }
    criterion_unknown_reason = {
        "approach": approach_unknown,
    } if approach_unknown else {}
    return {
        "departure": departure,
        "approach": approach,
        "zone_readability": "clear" if candidate.get("boundary_status") == "clear" else "unclear",
        "zone_boundary_agreement": "single_model_only",
        "confidence": candidate.get("confidence"),
        "evidence": departure_evidence,
        "unknown_reason": approach_unknown,
        "criteria": criteria,
        "criterion_evidence": criterion_evidence,
        "criterion_unknown_reason": criterion_unknown_reason,
        "review_independent": False,
        "review_status": "SINGLE_MODEL_HISTORICAL_ACCEPTED",
        "vision_provider": "not_requested",
        "vision_model": None,
        "review_route": "single_model_no_second_pass",
        "review_independence_type": "not_applicable_single_model_historical",
        "review_attempts": [],
        "review_fallback_reason": "",
        "error": "",
    }


def review_candidate_for_mode(bars, candidate, m15_bars=None,
                              require_independent_review=True):
    if require_independent_review:
        return review_candidate_independently(
            bars, candidate, m15_bars=m15_bars
        )
    return build_single_model_review(candidate)


def review_candidate_independently(bars, candidate, m15_bars=None):
    """Route independent visual review with the checkpoint-bounded M15 path."""
    providers = ",".join(name for name, configured in (("gemini", bool(AI)), ("openrouter", bool(OPENROUTER_AI)), ("groq", bool(GROQ_AI))) if configured) or "none"
    started = time.monotonic()
    _replay_log(f"START provider_review providers={providers} tf={candidate.get('tf', 'unknown')}")
    try:
        result = assess_candidate_second_pass(
            bars, candidate,
            m15_bars=m15_bars,
            gemini_api_key=AI,
            gemini_model=MODEL,
            openrouter_api_key=OPENROUTER_AI,
            openrouter_model=OPENROUTER_REVIEW_MODEL,
            groq_api_key=GROQ_AI,
            gemini_review_model=GEMINI_LAST_RESORT_MODEL,
        )
        _replay_step_done("provider_review", started, provider=result.get("vision_provider", "unknown"))
        return result
    except Exception as exc:
        _replay_step_done("provider_review", started, result="exception", error=str(exc)[:120])
        return unavailable_review(f"independent_review_failed: {str(exc)[:300]}")


def candle_close_time(bar, interval):
    """Return the actual close boundary; never expose an unfinished HTF candle."""
    stamp = parse_utc(bar["time"])
    if interval == "1month":
        year, month = stamp.year, stamp.month
        if month == 12:
            return dt.datetime(year + 1, 1, 1, tzinfo=dt.timezone.utc)
        return dt.datetime(year, month + 1, 1, tzinfo=dt.timezone.utc)
    if interval == "1week":
        return stamp + dt.timedelta(days=7)
    delta = {name: duration for name, _label, duration in TFS}[interval]
    return stamp + delta


def build_checkpoints(histories, n, replay_start=None, replay_end=None):
    """Build chronological checkpoints, requiring 20 closed context bars per TF."""
    if replay_start is None:
        warmup = max(
            parse_utc(histories[label][0]["time"]) + delta * 19
            for _interval, label, delta in TFS
        )
        start = warmup
    else:
        start = replay_start
        for interval, label, _delta in TFS:
            ready = sum(
                1 for bar in histories[label]
                if candle_close_time(bar, interval) <= start
            )
            if ready < 20:
                raise RuntimeError(
                    f"{label}: only {ready} fully closed warm-up candles before replay start; need 20"
                )

    # Use the latest common closed time among daily and intraday data.
    end_labels = {"D1", "H4", "H1", "M15"}
    latest = []
    for interval, label, _delta in TFS:
        if label in end_labels:
            latest.append(max(candle_close_time(bar, interval) for bar in histories[label]))
    end = min(latest)
    if replay_end is not None:
        end = min(end, replay_end)
    if end <= start:
        raise RuntimeError("Insufficient overlapping closed-candle history for requested replay window")
    return [start + (end - start) * i / (n - 1) for i in range(n)]


def _fetch_twelvedata(interval, delta, days, now, context_days=0, outputsize=PAGE_SIZE):
    """Fetch every required closed candle using descending cursor pagination."""
    if not KEY:
        raise RuntimeError(
            f"{interval}: no valid cached snapshot and TWELVEDATA_API_KEY is missing"
        )
    start = now - dt.timedelta(days=days + context_days)
    cursor_end = now
    collected = {}
    request_count = 0

    while cursor_end > start and request_count < MAX_PAGES:
        params = urllib.parse.urlencode({
            "symbol": SYMBOL,
            "interval": interval,
            "outputsize": outputsize,
            "timezone": "UTC",
            "order": "desc",
            "end_date": cursor_end.strftime("%Y-%m-%d %H:%M:%S"),
            "apikey": KEY,
            "format": "JSON",
        })
        request = urllib.request.Request(
            API + "?" + params,
            headers={"User-Agent": "Gold-SD-Visual-Replay/2.0"},
        )
        payload = None
        for attempt in range(5):
            try:
                with urllib.request.urlopen(request, timeout=45) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == 4:
                    raise RuntimeError(
                        f"{interval}: Twelve Data request failed (HTTP {exc.code})"
                    ) from exc
                retry_after = exc.headers.get("Retry-After")
                try:
                    delay = float(retry_after) if retry_after else 20.0 * (attempt + 1)
                except (TypeError, ValueError):
                    delay = 20.0 * (attempt + 1)
                delay = min(max(delay, 5.0), 90.0)
                print(f"{interval}: Twelve Data rate limit; retrying in {delay:.0f}s")
                time.sleep(delay)

        request_count += 1
        if not isinstance(payload, dict) or "values" not in payload:
            message = payload.get("message") if isinstance(payload, dict) else "invalid provider response"
            raise RuntimeError(f"{interval}: {message}")
        values = payload["values"]
        if not values:
            break

        stamps = []
        for item in values:
            stamp = parse_utc(item["datetime"])
            stamps.append(stamp)
            bar = {
                "time": item["datetime"],
                **{key: float(item[key]) for key in ("open", "high", "low", "close")},
            }
            if stamp >= start and candle_close_time(bar, interval) <= now:
                collected[bar["time"]] = bar

        oldest = min(stamps)
        if oldest <= start:
            break
        if len(values) < outputsize:
            # A few missing bars at the exact lookback boundary can be caused
            # by a market closure; larger gaps mean provider truncation.
            if oldest - start > max(delta * 3, dt.timedelta(days=3)):
                raise RuntimeError(
                    f"{interval}: incomplete history; oldest candle {oldest.isoformat()} "
                    f"is too recent for required context beginning {start.isoformat()}"
                )
            break
        next_end = oldest - dt.timedelta(seconds=1)
        if next_end >= cursor_end:
            raise RuntimeError(f"{interval}: pagination made no progress")
        cursor_end = next_end
        if cursor_end > start:
            time.sleep(8.5)

    if request_count >= MAX_PAGES:
        oldest_loaded = min((parse_utc(x) for x in collected), default=now)
        if oldest_loaded > start + dt.timedelta(days=3):
            raise RuntimeError(f"{interval}: exceeded {MAX_PAGES} pages; history is incomplete")

    bars = [collected[key] for key in sorted(collected)]
    import math
    for bar in bars:
        values = [bar[key] for key in ("open", "high", "low", "close")]
        if not all(math.isfinite(value) for value in values):
            raise RuntimeError(f"{interval}: non-finite OHLC value")
        if (bar["high"] < max(bar["open"], bar["close"], bar["low"])
                or bar["low"] > min(bar["open"], bar["close"], bar["high"])):
            raise RuntimeError(f"{interval}: invalid OHLC ordering")
    if len(bars) < 20:
        raise RuntimeError(f"Insufficient fully closed {interval} candles: {len(bars)}")
    print(f"{interval}: {len(bars)} closed candles across {request_count} request(s)")
    return bars



def parse_replay_end_date(value, required=False):
    """Parse YYYY-MM-DD as an exclusive next-midnight UTC replay boundary."""
    if not value:
        if required:
            raise SystemExit("REPLAY_END_DATE is required for this historical replay")
        return None
    try:
        day = dt.datetime.strptime(value, "%Y-%m-%d").date()
        if day.strftime("%Y-%m-%d") != value:
            raise ValueError("date must be zero-padded YYYY-MM-DD")
    except (TypeError, ValueError) as exc:
        raise SystemExit("REPLAY_END_DATE must use YYYY-MM-DD format") from exc
    return dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min,
                               tzinfo=dt.timezone.utc)


def fetch(interval, delta, days, now, context_days=0, outputsize=PAGE_SIZE):
    """Reuse a validated local Twelve Data snapshot before making API requests."""
    from services.historical_data_cache import load_snapshot, save_snapshot

    cache_root = Path(os.getenv("HISTORICAL_DATA_CACHE_DIR", ".cache/market-data"))
    cache_path = cache_root / f"xauusd_{interval}.json"
    required_start = now - dt.timedelta(days=days + context_days)
    cached = load_snapshot(
        cache_path, interval=interval, required_start=required_start,
        latest_allowed_age=max(delta * 2, dt.timedelta(days=1)),
        now=now,
    )
    if cached is not None:
        bars = cached
        print(f"{interval}: reused {len(bars)} cached candles; Twelve Data requests: 0")
        return bars

    bars = _fetch_twelvedata(interval, delta, days, now, context_days, outputsize)
    save_snapshot(cache_path, interval=interval, bars=bars, fetched_at=now)
    print(f"{interval}: saved {len(bars)} candles to {cache_path}")
    return bars


def historical_candidates_for_checkpoint(records, checkpoint_index):
    """Deduplicate accepted zones observed by this checkpoint, never future zones."""
    accepted = {
        "VISUAL_REVIEW_AGREED",
        "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED",
        "GEMINI_SINGLE_PROVIDER_ACCEPTED",
        "SINGLE_MODEL_HISTORICAL_ACCEPTED",
    }
    eligible = [
        row for row in records
        if row.get("status") in accepted
        and int(row.get("checkpoint", 0)) <= int(checkpoint_index)
    ]
    return deduplicate_zone_candidates(eligible)


def attach_execution_evidence(records, outcomes):
    """Write the deterministic full-score result back to its source replay row."""
    indexed = {}
    for outcome in outcomes:
        key = (
            outcome.get("checkpoint"), outcome.get("timeframe"),
            outcome.get("origin_start"), outcome.get("direction"),
            float(outcome.get("zone_low")), float(outcome.get("zone_high")),
        )
        indexed[key] = outcome

    for record in records:
        if not all(k in record for k in ("checkpoint", "tf", "origin_start", "direction", "low", "high")):
            continue
        key = (
            record["checkpoint"], record["tf"], record["origin_start"],
            record["direction"], float(record["low"]), float(record["high"]),
        )
        outcome = indexed.get(key)
        if outcome is None:
            continue
        evaluation = outcome.get("evaluation") or {}
        score = evaluation.get("score")
        record["final_score_complete"] = score is not None
        record["final_score_total"] = score
        record["final_criteria"] = evaluation.get("criteria")
        record["evaluation_status"] = evaluation.get("status", "unknown")
        record["evaluation_reason"] = evaluation.get("reason")
        record["evaluation_unknown"] = evaluation.get("unknown", [])
        record["evaluation_blockers"] = evaluation.get("blockers", [])
        record["rr_points"] = (evaluation.get("criteria") or {}).get("risk_reward")
        record["entry"] = evaluation.get("entry")
        record["stop"] = evaluation.get("stop")
        record["target"] = evaluation.get("target")
        record["m15_confirmation"] = outcome.get("m15_confirmation")
        from services.ai_code_agreement import compare_ai_code_assessments
        merged_criteria = dict(record.get("partial_criteria") or {})
        for criterion, value in (evaluation.get("criteria") or {}).items():
            if value is not None:
                merged_criteria[criterion] = value
        comparison_evaluation = dict(evaluation)
        comparison_evaluation["criteria"] = merged_criteria
        record["ai_code_agreement"] = compare_ai_code_assessments(
            outcome.get("ai_assessment"), comparison_evaluation
        )
    return records



def build_case_diagnostics(records):
    """Produce an auditable, case-level index without relaxing PDF entry rules."""
    explanations = {
        "approach_unresolved": "The source-zone return is not complete or its path cannot yet be classified; criterion 6 remains unscored.",
        "confirmation_missing": "No valid closed M15 confirmation was evidenced after the return; the setup cannot enter.",
        "d1_h4_duration_disagreement_or_missing_bars": "D1/H4 base-duration evidence is missing or inconsistent; duration points remain unknown.",
        "prior_opposing_destination_missing": "No eligible, historically reached opposing destination was evidenced; R:R cannot be calculated.",
        "risk_reward_below_minimum_1_2": "The measured reward/risk is below the mandatory 1:2 minimum; reject the setup.",
    }
    cases = []
    accepted_statuses = ("VISUAL_REVIEW_AGREED", "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED", "GEMINI_SINGLE_PROVIDER_ACCEPTED", "SINGLE_MODEL_HISTORICAL_ACCEPTED")
    for row in records:
        if row.get("status") not in accepted_statuses:
            continue
        blockers = list(row.get("evaluation_blockers") or [])
        reason = row.get("evaluation_reason")
        if reason and reason not in blockers:
            blockers.append(reason)
        cases.append({
            "case_id": row.get("case_id"),
            "checkpoint": row.get("checkpoint"),
            "time_utc": row.get("time_utc"),
            "timeframe": row.get("tf"),
            "direction": row.get("direction"),
            "zone": {"low": row.get("low"), "high": row.get("high")},
            "origin": {"start": row.get("origin_start"), "end": row.get("origin_end")},
            "visual_review": {
                "provider": row.get("review_provider"),
                "model": row.get("review_model"),
                "independent": row.get("review_independent", False),
                "departure": row.get("review_departure"),
                "approach": row.get("approach"),
                "readability": row.get("readability"),
                "boundary_agreement": row.get("zone_boundary_agreement"),
                "confidence": row.get("review_confidence"),
                "evidence": row.get("review_evidence"),
                "unknown_reason": row.get("unknown_reason"),
            },
            "criteria": row.get("final_criteria") or row.get("partial_criteria"),
            "score": row.get("final_score_total"),
            "evaluation_status": row.get("evaluation_status"),
            "blockers": blockers,
            "blocker_explanations": [explanations.get(item, "Requires case-level review; no rule is changed automatically.") for item in blockers],
            "mtf_aligned_timeframes": row.get("mtf_aligned_timeframes", []),
            "m15_confirmation": row.get("m15_confirmation"),
            "chart_path": row.get("chart_path", ""),
            "chart_error": row.get("chart_error", ""),
        })
    return {
        "schema_version": 1,
        "case_count": len(cases),
        "accepted_visual_cases": len(cases),
        "gemini_single_provider_is_not_independent": True,
        "cases": cases,
        "interpretation": "Diagnostics only. Unknown criteria remain unscored; no strategy threshold or entry rule is altered.",
    }

def build_review_policy(records):
    """Describe the providers actually attempted and the independent-review outcome."""
    route_counts = {}
    fallback_reasons = []
    independent = 0
    attempts_by_provider = {}
    attempts_by_model = {}
    independence_type_counts = {}
    for row in records:
        route = str(row.get("review_route") or "unknown")
        route_counts[route] = route_counts.get(route, 0) + 1
        if row.get("review_independent") is True:
            independent += 1
        independence_type = str(row.get("review_independence_type") or "unknown")
        independence_type_counts[independence_type] = independence_type_counts.get(independence_type, 0) + 1
        for attempt in row.get("review_attempts") or []:
            provider = str(attempt.get("provider") or "unknown")
            attempts_by_provider[provider] = attempts_by_provider.get(provider, 0) + 1
            model = str(attempt.get("model") or "").strip()
            if model:
                attempts_by_model[model] = attempts_by_model.get(model, 0) + 1
            if attempt.get("error"):
                fallback_reasons.append({
                    "provider": provider, "model": model,
                    "reason": str(attempt["error"])[:300]
                })
        if row.get("review_fallback_reason") and not row.get("review_attempts"):
            fallback_reasons.append({
                "provider": route, "reason": str(row["review_fallback_reason"])[:300]
            })
    total = len(records)
    if independent == total and total:
        status = "independent_review_completed_for_all_candidates"
    elif independent:
        status = "independent_review_partially_completed"
    elif total:
        status = "no_independent_reviews_completed"
    else:
        status = "no_candidates_reviewed"
    policy = (
        "Gemini detections: Groq preferred, automatic OpenRouter fallback on any "
        "Groq failure, then a distinct Gemini model as last resort; "
        "OpenRouter detections: Gemini reviewer; "
        + status
    )
    return {
        "policy": policy,
        "status": status,
        "candidates_reviewed": total,
        "independent_reviews": independent,
        "route_counts": route_counts,
        "attempts_by_provider": attempts_by_provider,
        "attempts_by_model": attempts_by_model,
        "independence_type_counts": independence_type_counts,
        "fallback_failures": fallback_reasons,
    }


def review_policy_for_mode(records, require_independent_review):
    if require_independent_review:
        return build_review_policy(records)
    candidates = sum(
        1 for row in records
        if row.get("status") == "SINGLE_MODEL_HISTORICAL_ACCEPTED"
    )
    return {
        "policy": "single_model_historical_backtest",
        "status": "independent_review_skipped_by_configuration",
        "independent_review_required": False,
        "second_pass_requests": 0,
        "single_model_candidates": candidates,
        "independent_reviews": 0,
        "provenance": "Primary detector only; this is not independent or dual-model validation.",
        "unknown_criteria_policy": "Unknown or unsupported criteria remain null and cannot qualify a trade.",
    }


def main():
    # Create the output directory before any network/AI work so partial evidence
    # is always uploadable, even when a provider quota is exhausted.
    OUT.mkdir(parents=True, exist_ok=True)
    require_independent_review = parse_require_independent_review()
    require_m15_for_all_setups = parse_require_m15_for_all_setups()
    if not require_independent_review and not AI:
        raise SystemExit(
            "Single-model historical mode requires GEMINI_API_KEY for the primary detector"
        )
    if not AI and not OPENROUTER_AI and not GROQ_AI:
        raise SystemExit("Missing vision credentials: configure GEMINI_API_KEY, OPENROUTER_API_KEY, or GROQ_API_KEY")
    days = int(os.getenv("REPLAY_DAYS") or "90")
    count = int(os.getenv("REPLAY_SNAPSHOTS") or "2")
    if not 7 <= days <= 90 or not 2 <= count <= 12:
        raise SystemExit("Invalid replay window/snapshot count")

    require_fixed_end = os.getenv("REPLAY_END_DATE_REQUIRED", "").strip().lower() in ("1", "true", "yes")
    requested_replay_end = parse_replay_end_date(
        os.getenv("REPLAY_END_DATE", "").strip(), required=require_fixed_end
    )
    now = dt.datetime.now(dt.timezone.utc)
    fetch_days = days
    if requested_replay_end is not None and requested_replay_end < now:
        fetch_days += (now - requested_replay_end).days + 1
    histories = {}
    for interval, label, delta in TFS:
        histories[label] = fetch(
            interval, delta, fetch_days, now,
            context_days=CONTEXT_DAYS[label],
        )
        time.sleep(8.5)

    # Automatic mode uses latest common close; fixed mode requires the exact
    # requested UTC boundary and never silently shifts the replay window.
    end_labels = {"D1", "H4", "H1", "M15"}
    latest_common_closed = min(
        max(candle_close_time(bar, interval) for bar in histories[label])
        for interval, label, _delta in TFS if label in end_labels
    )
    if requested_replay_end is not None:
        if latest_common_closed < requested_replay_end:
            raise SystemExit(
                "REPLAY_END_DATE unavailable across D1/H4/H1/M15: "
                f"requested={requested_replay_end.isoformat()}, "
                f"latest_common_closed={latest_common_closed.isoformat()}"
            )
        replay_end = requested_replay_end
    else:
        replay_end = latest_common_closed
    replay_start = replay_end - dt.timedelta(days=days)
    checkpoints = build_checkpoints(
        histories, count, replay_start=replay_start, replay_end=replay_end
    )
    checkpoint_entries = list(enumerate(checkpoints, 1))
    sample_raw = os.getenv("REPLAY_SAMPLE_CHECKPOINT_INDICES", "").strip()
    if sample_raw:
        try:
            selected = sorted({int(item.strip()) for item in sample_raw.split(",") if item.strip()})
        except ValueError as exc:
            raise SystemExit("REPLAY_SAMPLE_CHECKPOINT_INDICES must be comma-separated integers") from exc
        if not selected or any(index < 1 or index > len(checkpoints) for index in selected):
            raise SystemExit(f"Sample checkpoint indices must be between 1 and {len(checkpoints)}")
        checkpoint_entries = [(index, point) for index, point in checkpoint_entries if index in selected]
        print(f"Selected replay checkpoints: {selected} of {len(checkpoints)}")
    records = []
    ai_provider_blocked = False
    for checkpoint_index, point in checkpoint_entries:
        checkpoint_started = time.monotonic()
        _replay_log(f"START checkpoint index={checkpoint_index}/{count} time={point.isoformat()}")
        for interval, label, _delta in TFS:
            timeframe_started = time.monotonic()
            _replay_log(f"START timeframe checkpoint={checkpoint_index} tf={label}")
            available = [
                bar for bar in histories[label]
                if candle_close_time(bar, interval) <= point
            ]
            if len(available) < 20:
                records.append({
                    "checkpoint": checkpoint_index, "time_utc": point.isoformat(),
                    "tf": label, "status": "INSUFFICIENT_HISTORY",
                })
                continue
            window = available[-180:]
            try:
                detector_started = time.monotonic()
                _replay_log(f"START detector checkpoint={checkpoint_index} tf={label} bars={len(window)}")
                zones = detect_visual_zones(
                    window, label, AI, MODEL,
                    openrouter_api_key=(OPENROUTER_AI if require_independent_review else None),
                    openrouter_model=OPENROUTER_MODEL,
                    include_approach=not require_independent_review,
                )
                if not require_independent_review:
                    for detected_zone in zones:
                        if (
                            detected_zone.get("detector_provider") != "gemini"
                            or detected_zone.get("detector_model") != MODEL
                        ):
                            raise RuntimeError(
                                "Single-model historical mode requires the configured Gemini primary detector"
                            )
                _replay_step_done("detector", detector_started, checkpoint=checkpoint_index, tf=label, zones=len(zones))
                time.sleep(4.5)
                if not zones:
                    records.append({
                        "checkpoint": checkpoint_index, "time_utc": point.isoformat(),
                        "tf": label, "status": "NO_CLEAR_ZONE",
                    })
                for zone in zones:
                    candidate = {**zone, "tf": label, "created": zone["origin_start"]}
                    # Strict mode uses the independent second pass. Explicit historical
                    # single-model mode uses only primary-detector evidence and records
                    # its non-independent provenance without implying reviewer agreement.
                    checkpoint_m15_bars = [
                        bar for bar in histories["M15"]
                        if candle_close_time(bar, "15min") <= point
                    ]
                    _replay_log(f"START candidate_review checkpoint={checkpoint_index} tf={label} candidate_origin={zone.get('origin_start', 'unknown')}")
                    review = review_candidate_for_mode(
                        window, candidate, m15_bars=checkpoint_m15_bars,
                        require_independent_review=require_independent_review,
                    )
                    review_status = (
                        classify_visual_review(zone, review)
                        if require_independent_review
                        else "SINGLE_MODEL_HISTORICAL_ACCEPTED"
                    )
                    agreed = review_status in (
                        "VISUAL_REVIEW_AGREED",
                        "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED",
                        "GEMINI_SINGLE_PROVIDER_ACCEPTED",
                        "SINGLE_MODEL_HISTORICAL_ACCEPTED",
                    )
                    departure_unresolved = review_status == "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED"
                    case_id = (
                        f"cp{checkpoint_index:02d}_{label}_{zone['direction']}_"
                        f"{str(zone['origin_start']).replace(':', '-').replace(' ', '_')}"
                    )
                    chart_rel_path = ""
                    chart_error = ""
                    try:
                        chart_dir = OUT / "charts"
                        chart_dir.mkdir(parents=True, exist_ok=True)
                        chart_name = case_id + ".png"
                        render_started = time.monotonic()
                        _replay_log(f"START chart_render checkpoint={checkpoint_index} tf={label} file={chart_name}")
                        chart_bytes = render_candidate_chart(
                            window, candidate, m15_bars=checkpoint_m15_bars
                        )
                        (chart_dir / chart_name).write_bytes(chart_bytes)
                        _replay_step_done("chart_render_and_save", render_started, checkpoint=checkpoint_index, tf=label, bytes=len(chart_bytes))
                        chart_rel_path = "charts/" + chart_name
                    except Exception as chart_exc:
                        chart_error = str(chart_exc)[:300]
                    if review_status == "REVIEW_UNAVAILABLE":
                        ai_provider_blocked = True
                        _replay_log("Gemini visual assessment unavailable; candidates remain unscored.")
                    origin_index = next(
                        (i for i, bar in enumerate(available)
                         if bar["time"] == (zone.get("origin_end") or zone["origin_start"])),
                        None,
                    )
                    if origin_index is None:
                        raise RuntimeError("Origin candle is absent from closed history")
                    visits_started = time.monotonic()
                    _replay_log(f"START zone_visit_trace checkpoint={checkpoint_index} tf={label} bars={len(available)}")
                    visit_trace = trace_zone_visits(
                        available, zone["low"], zone["high"], origin_index
                    )
                    _replay_step_done("zone_visit_trace", visits_started, checkpoint=checkpoint_index, tf=label, visits=visit_trace.get("visit_count", 0))
                    visits = visit_trace["visit_count"]
                    origin_close = parse_utc(
                        zone.get("origin_end_close")
                        or candle_close_time(available[origin_index], interval)
                    )
                    d1_after = [
                        bar for bar in histories["D1"]
                        if origin_close <= parse_utc(bar["time"])
                        and candle_close_time(bar, "1day") <= point
                    ]
                    h4_after = [
                        bar for bar in histories["H4"]
                        if origin_close <= parse_utc(bar["time"])
                        and candle_close_time(bar, "4h") <= point
                    ]
                    duration = duration_points_by_timeframe(
                        d1_after, h4_after, zone["low"], zone["high"]
                    )
                    # Preliminary diagnostics do not guess an opposing target or R:R.
                    # The execution evaluator resolves them later from closed history.
                    partial_score = score_six_criteria(
                        departure_visual=(
                            review["departure"] if agreed and not departure_unresolved else None
                        ),
                        approach_visual=review.get("approach"),
                        rr_points=None,
                        mtf_points=None,
                        visits=visits,
                        duration_points_value=duration["score"],
                    )
                    records.append({
                        "case_id": case_id,
                        "chart_path": chart_rel_path,
                        "chart_error": chart_error,
                        "checkpoint": checkpoint_index,
                        "time_utc": point.isoformat(),
                        "tf": label,
                        "status": review_status,
                        "direction": zone["direction"],
                        "low": zone["low"],
                        "high": zone["high"],
                        "origin_start": zone["origin_start"],
                        "origin_end": zone["origin_end"],
                        "origin_end_close": zone.get("origin_end_close"),
                        "detector_departure": zone["departure"],
                        "departure": ("diagonal" if departure_unresolved else review["departure"]),
                        "departure_unresolved": departure_unresolved,
                        "reference_candle_time": zone.get("reference_candle_time"),
                        "reference_candle_range": zone.get("reference_candle_range"),
                        "review_departure": review.get("departure"),
                        "departure_disagreement": departure_unresolved,
                        "approach": review.get("approach"),
                        "readability": review["zone_readability"],
                        "zone_boundary_agreement": review.get("zone_boundary_agreement", "uncertain"),
                        "detector_confidence": zone["confidence"],
                        "detector_provider": zone.get("detector_provider", "unknown"),
                        "detector_model": zone.get("detector_model", "unknown"),
                        "review_provider": review.get("vision_provider", "unknown"),
                        "review_model": review.get("vision_model", "unknown"),
                        "review_route": review.get("review_route", "unknown"),
                        "review_independence_type": review.get("review_independence_type", "unknown"),
                        "review_independent": review.get("review_independent") is True,
                        "review_fallback_reason": review.get("review_fallback_reason", ""),
                        "review_attempts": review.get("review_attempts", []),
                        "review_error": review.get("error", ""),
                        "detector_fallback_reason": zone.get("fallback_reason", ""),
                        "review_confidence": review.get("confidence"),
                        "ai_assessment": {
                            "status": (
                                "complete" if isinstance(review.get("criteria"), dict)
                                and all(review["criteria"].get(key) is not None for key in (
                                    "departure", "risk_reward", "multi_timeframe",
                                    "visits", "duration", "approach",
                                )) else "partial"
                            ),
                            "independent": review.get("review_independent") is True,
                            "criteria": review.get("criteria", {}),
                            "criterion_evidence": review.get("criterion_evidence", {}),
                            "criterion_unknown_reason": review.get("criterion_unknown_reason", {}),
                        },
                        "evidence": zone["evidence"],
                        "review_evidence": review.get("evidence", ""),
                        "unknown_reason": review.get("unknown_reason", ""),
                        "zone_visits": visits,
                        "zone_visit_timestamps": visit_trace["visits"],
                        "zone_visit_merged_touch_clusters": visit_trace["merged_touch_clusters"],
                        "visit_points": partial_score["criteria"]["visits"],
                        "d1_duration_touch_count": duration["d1_count"],
                        "h4_duration_touch_count": duration["h4_count"],
                        "duration_points": duration["score"],
                        "rr_points": None,
                        "partial_criteria": partial_score["criteria"],
                        "final_score_complete": partial_score["complete"],
                        "final_score_total": partial_score["total"],
                    })
                    time.sleep(2)
            except Exception as exc:
                _replay_log(f"ERROR checkpoint={checkpoint_index} tf={label} error={str(exc)[:240]}")
                records.append({
                    "checkpoint": checkpoint_index, "time_utc": point.isoformat(),
                    "tf": label, "status": "ERROR", "error": str(exc)[:500],
                })
                print(f"{label}: {exc}")
                message = str(exc).upper()
                if ("429" in message or "RESOURCE_EXHAUSTED" in message
                        or "QUOTA EXCEEDED" in message or "RATE LIMIT" in message
                        or "GEMINI_BUDGET_EXHAUSTED" in message
                        or "OPENROUTER_BUDGET_EXHAUSTED" in message
                        or "VISION_TOTAL_BUDGET_EXHAUSTED" in message):
                    ai_provider_blocked = True
                    print("AI provider circuit breaker activated; remaining checkpoints will be recorded as blocked.")

            _replay_step_done("timeframe", timeframe_started, checkpoint=checkpoint_index, tf=label)
        _replay_step_done("checkpoint", checkpoint_started, checkpoint=checkpoint_index)

    # Only candidates accepted by a genuinely independent second provider
    # may participate in diagnostics and downstream scoring.
    approved_records = [
        record for record in records
        if record.get("status") in ("VISUAL_REVIEW_AGREED", "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED", "GEMINI_SINGLE_PROVIDER_ACCEPTED", "SINGLE_MODEL_HISTORICAL_ACCEPTED")
        and record.get("zone_boundary_agreement") == "agree"
        and all(key in record for key in ("direction", "low", "high"))
    ]
    by_checkpoint = {}
    for record in approved_records:
        by_checkpoint.setdefault(record["checkpoint"], {}).setdefault(
            record["tf"], []
        ).append(record)

    for record in approved_records:
        aligned = matching_lower_timeframes(
            record["tf"], (
                {**record, "departure": "diagonal"}
                if record.get("departure_unresolved") else record
            ), by_checkpoint.get(record["checkpoint"], {}),
            tolerance_alpha=MTF_TOLERANCE_ALPHA,
            tolerance_method=MTF_TOLERANCE_METHOD,
        )
        record["mtf_pair_diagnostics"] = diagnose_mtf_candidate_pairs(
            record["tf"], record, by_checkpoint.get(record["checkpoint"], {})
        )
        record["mtf_tolerance_sweep"] = compare_mtf_tolerance_variants(
            record["tf"], record, by_checkpoint.get(record["checkpoint"], {})
        )
        record["mtf_aligned_timeframes"] = aligned["aligned_timeframes"]
        record["mtf_matched_lower_timeframes"] = aligned["matched_lower_timeframes"]
        record["mtf_points"] = aligned["points"]
        record["partial_criteria"]["mtf"] = aligned["points"]
        from services.ai_code_agreement import compare_ai_code_assessments
        record["ai_code_agreement"] = compare_ai_code_assessments(
            record.get("ai_assessment"),
            {"partial_criteria": record.get("partial_criteria"), "status": "partial", "score": None},
        )
        # A sharp parent zone is valid even without a lower-frame match;
        # criterion 3 then contributes zero. Only a diagonal parent requires
        # sharp lower-timeframe confirmation before it can be considered.
        review_agreed = record.get("status") in ("VISUAL_REVIEW_AGREED", "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED", "GEMINI_SINGLE_PROVIDER_ACCEPTED", "SINGLE_MODEL_HISTORICAL_ACCEPTED")
        sharp_parent = record.get("departure") == "sharp"
        record["mtf_eligible"] = bool(
            review_agreed and (sharp_parent or aligned["eligible"])
        )
        record["mtf_rejection_reason"] = (
            "" if record["mtf_eligible"]
            else (aligned["rejection_reason"] or "visual_review_not_agreed")
        )

    # Full scoring and forward simulation are wired here. Unknown inputs remain blocked.
    tick_raw = os.getenv("GOLD_TICK_SIZE", "").strip()
    cost_raw = os.getenv("PDF_COST_PER_SIDE", "").strip()
    stop_buffer_raw = os.getenv("PDF_STOP_BUFFER_MIN", "").strip()
    tick_size = float(tick_raw) if tick_raw else None
    cost_per_side = float(cost_raw) if cost_raw else None
    stop_buffer_min = float(stop_buffer_raw) if stop_buffer_raw else None
    if tick_size is not None and (not math.isfinite(tick_size) or tick_size <= 0):
        raise SystemExit("GOLD_TICK_SIZE must be finite and positive")
    if cost_per_side is not None and (not math.isfinite(cost_per_side) or cost_per_side < 0):
        raise SystemExit("PDF_COST_PER_SIDE must be finite and non-negative")
    if stop_buffer_min is not None and (not math.isfinite(stop_buffer_min) or stop_buffer_min <= 0):
        raise SystemExit("PDF_STOP_BUFFER_MIN must be finite and positive")
    target_policy = os.getenv("PDF_TARGET_POLICY", "unresolved").strip()
    if target_policy not in ("unresolved", "first_reached_opposing_zone"):
        raise SystemExit("Unsupported PDF_TARGET_POLICY")

    # Compare an optimistic published-minimum-spread floor with a 2x spread stress case.
    # cost_per_side is the adverse half-spread charged on both entry and exit.
    stress_raw = os.getenv("PDF_COST_PER_SIDE_STRESS", "").strip()
    stress_cost = float(stress_raw) if stress_raw else None
    if stress_cost is not None and (not math.isfinite(stress_cost) or stress_cost < 0):
        raise SystemExit("PDF_COST_PER_SIDE_STRESS must be finite and non-negative")
    scenarios = [("baseline_cost", cost_per_side)]
    if stress_cost is not None and stress_cost != cost_per_side:
        scenarios.append(("stress_cost", stress_cost))

    post_eval_started = time.monotonic()
    _replay_log(
        f"START post_checkpoint_evaluation checkpoints={len(checkpoint_entries)} "
        f"approved_candidates={len(approved_records)} scenarios={len(scenarios)}"
    )
    scenario_results = {}
    for scenario_name, scenario_cost in scenarios:
        scenario_outcomes = []
        executed_zone_keys = set()
        for checkpoint_index, point in checkpoint_entries:
            checkpoint_records = [row for row in records if row.get("checkpoint") == checkpoint_index]
            closed_by_tf = {}
            for interval, label, _delta in TFS:
                closed_by_tf[label] = [
                    bar for bar in histories[label]
                    if candle_close_time(bar, interval) <= point
                ]
            checkpoint_text = point.strftime("%Y-%m-%d %H:%M:%S")
            evaluated = evaluate_replay_checkpoint(
                records=checkpoint_records, closed_bars_by_tf=closed_by_tf,
                future_m15_bars=histories["M15"], checkpoint_time=checkpoint_text,
                tick_size=tick_size, cost_per_side=scenario_cost,
                stop_buffer_min=stop_buffer_min,
                target_policy=target_policy,
                mtf_tolerance_alpha=MTF_TOLERANCE_ALPHA,
                mtf_tolerance_method=MTF_TOLERANCE_METHOD,
                require_m15_for_all_setups=require_m15_for_all_setups,
                allow_single_model_targets=not require_independent_review,
                historical_candidate_records=historical_candidates_for_checkpoint(
                    records, checkpoint_index
                ),
            )
            for outcome in evaluated:
                outcome["checkpoint"] = checkpoint_index
                outcome["checkpoint_time_utc"] = point.isoformat()
                evaluation = outcome.get("evaluation") or {}
                if evaluation.get("status") == "eligible":
                    identity = (
                        outcome.get("timeframe"), outcome.get("origin_start"),
                        outcome.get("direction"), float(outcome.get("zone_low")),
                        float(outcome.get("zone_high")),
                    )
                    # A zone reappearing at later checkpoints must not create duplicate trades.
                    if identity in executed_zone_keys:
                        continue
                    executed_zone_keys.add(identity)
                scenario_outcomes.append(outcome)
        scenario_results[scenario_name] = {
            "cost_per_side": scenario_cost,
            "summary": summarize_replay_execution(scenario_outcomes),
            "setups": scenario_outcomes,
        }

    _replay_step_done(
        "post_checkpoint_evaluation", post_eval_started,
        scenarios=len(scenario_results),
        evaluated_setups=sum(len(item["setups"]) for item in scenario_results.values()),
    )
    execution_outcomes = scenario_results["baseline_cost"]["setups"]
    attach_execution_evidence(records, execution_outcomes)
    case_diagnostics = build_case_diagnostics(records)
    (OUT / "case_diagnostics.json").write_text(
        json.dumps(case_diagnostics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    from services.ai_feedback_ledger import build_agreement_feedback_report
    agreement_feedback = build_agreement_feedback_report(records)
    (OUT / "agreement_feedback.json").write_text(
        json.dumps(agreement_feedback, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    execution_summary = summarize_replay_execution(execution_outcomes)
    execution_summary["cost_sensitivity"] = {
        name: {
            "cost_per_side": item["cost_per_side"],
            "performance": item["summary"]["performance"],
            "eligible_setups": item["summary"]["score_9_or_10"],
        }
        for name, item in scenario_results.items()
    }
    execution_summary["agreement_feedback_status_counts"] = agreement_feedback["status_counts"]
    execution_summary["recurring_review_targets"] = agreement_feedback["recurring_review_targets"]
    execution_summary["independent_ai_assessment_ready"] = agreement_feedback["pipeline_readiness"]["independent_six_criterion_ai_assessment_available"]
    execution_summary.update({
        "target_policy": target_policy, "tick_size": tick_size,
        "cost_per_side": cost_per_side, "stop_buffer_min": stop_buffer_min,
        "require_m15_for_all_setups": require_m15_for_all_setups,
        "execution_timeframe": "M15",
        "price_data": "Twelve Data XAU/USD reference feed, not HFM XAUUSDc quotes",
        "cost_model_note": "Baseline uses half of HFM published minimum Cent XAUUSD spread per side; stress scenario doubles that spread. Variable historical spread and slippage are unavailable, so results are proxy estimates, not broker-exact. Stop-buffer floor is configured separately and remains identical across cost scenarios.",
    })
    (OUT / "execution.json").write_text(
        json.dumps({"summary": execution_summary, "setups": execution_outcomes, "scenarios": scenario_results},
                   ensure_ascii=False, indent=2), encoding="utf-8"
    )

    (OUT / "replay.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    fields = sorted({key for record in records for key in record})
    with (OUT / "replay.csv").open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)

    sweep_groups = {}
    for record in approved_records:
        for variant in record.get("mtf_tolerance_sweep", []):
            key = (variant["method"], round(float(variant["alpha"]), 4))
            group = sweep_groups.setdefault(key, {
                "method": key[0], "alpha": key[1], "candidate_count": 0,
                "eligible_count": 0, "points_total": 0,
                "points_distribution": {"0": 0, "1": 0, "2": 0},
                "matched_frame_count_total": 0,
            })
            group["candidate_count"] += 1
            group["eligible_count"] += int(bool(variant.get("eligible")))
            group["points_total"] += int(variant["points"])
            group["points_distribution"][str(int(variant["points"]))] += 1
            group["matched_frame_count_total"] += len(variant.get("aligned_timeframes", []))
    mtf_tolerance_comparison = []
    for key in sorted(sweep_groups):
        group = sweep_groups[key]
        n = group["candidate_count"]
        mtf_tolerance_comparison.append({
            **group,
            "mean_mtf_points": round(group["points_total"] / n, 4) if n else None,
            "mean_aligned_timeframes": round(group["matched_frame_count_total"] / n, 4) if n else None,
        })
    (OUT / "mtf_tolerance_comparison.json").write_text(
        json.dumps({
            "source": "Gemini-assessed zones (single-provider, non-independent) or independently approved zones",
            "variants": mtf_tolerance_comparison,
            "selection": "diagnostic only; production tolerance remains zero until reviewed",
        }, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    counts = {}
    for record in records:
        counts[record["status"]] = counts.get(record["status"], 0) + 1
    error_count = counts.get("ERROR", 0)
    review_policy_details = review_policy_for_mode(records, require_independent_review)
    summary = {
        "provider": "Twelve Data",
        "vision_provider": (
            "Gemini primary detector only; independent second-pass review explicitly skipped"
            if not require_independent_review else
            "Gemini primary detector; independent review order: Groq, OpenRouter with openrouter/free fallback, then a distinct Gemini last-resort model"
        ),
        "require_independent_review": require_independent_review,
        "require_m15_for_all_setups": require_m15_for_all_setups,
        "review_mode": (
            "independent_dual_model_review" if require_independent_review
            else "single_model_historical_backtest"
        ),
        "vision_provider_usage": provider_usage(),
        "vision_cache_usage": {
            "cache_hits": provider_usage()["cache_hits"],
            "cache_misses": provider_usage()["cache_misses"],
        },
        "gemini_request_usage": request_usage(),
        "configured_vision_providers": [
            name for name, configured in (("gemini", bool(AI)), ("openrouter", bool(OPENROUTER_AI)), ("groq", bool(GROQ_AI)))
            if configured
        ],
        "symbol": SYMBOL,
        "requested_replay_days": days,
        "requested_replay_end_date": os.getenv("REPLAY_END_DATE", "").strip() or None,
        "replay_end_date_fixed": requested_replay_end is not None,
        "checkpoints": len(checkpoints),
        "selected_checkpoint_indices": [index for index, _point in checkpoint_entries],
        "model": MODEL,
        "detector_model": MODEL,
        "detector_provider_required": "gemini" if not require_independent_review else None,
        "second_pass_providers_used": (
            None if require_independent_review else []
        ),
        "review_model": REVIEW_MODEL if require_independent_review else None,
        "gemini_last_resort_review_model": GEMINI_LAST_RESORT_MODEL if require_independent_review else None,
        "review_policy": review_policy_details["policy"],
        "review_policy_details": review_policy_details,
        "mtf_tolerance_alpha": MTF_TOLERANCE_ALPHA,
        "mtf_tolerance_method": MTF_TOLERANCE_METHOD,
        "mtf_tolerance_default": "zero_until_sweep_review",
        "mtf_tolerance_variants": mtf_tolerance_comparison,
        "mtf_tolerance_sweep_candidates": len(approved_records),
        "openrouter_model": OPENROUTER_MODEL,
        "timeframes": [label for _interval, label, _delta in TFS],
        "replay_start_utc": replay_start.isoformat(),
        "last_common_closed_checkpoint_utc": checkpoints[-1].isoformat(),
        "records": len(records),
        "status_counts": counts,
        "errors": error_count,
        "execution_summary": execution_summary,
        "target_policy": target_policy,
        "tick_size": tick_size,
        "cost_per_side": cost_per_side,
        "scope": (
            "Primary-model visual detection without independent second-pass review; "
            "complete PDF scoring only where all criteria are evidenced, with M15 "
            "confirmation, opposing-zone target, R:R and forward simulation gates unchanged."
            if not require_independent_review else
            "Visual detection, independent AI review, complete PDF scoring where all inputs are known, and M15 forward simulation where explicitly configured."
        ),
        "not_computed": (
            (["Final six-criterion /10 score", "Source-defined opposing target and reward/risk",
              "Trade entry/stop levels"] if execution_summary["complete_scores"] == 0 else [])
            + (["Trade simulation"] if execution_summary["simulated_setups"] == 0 else [])
            + (["Win rate", "Profit factor", "Net R"] 
               if execution_summary["performance"]["closed_trades"] == 0 else [])
        ),
        "ai_provider_blocked": ai_provider_blocked,
        "warning": execution_summary["warning"],
    }
    (OUT / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if error_count:
        raise SystemExit(
            f"Replay contains {error_count} API/processing error(s); refusing a green workflow."
        )
    if ai_provider_blocked:
        raise SystemExit(
            "Replay incomplete: independent vision review became unavailable; evidence was saved."
        )


if __name__ == "__main__":
    main()
