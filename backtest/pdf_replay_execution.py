"""Connect PDF-qualified visual replay candidates to conservative trade simulation.

Target selection is deliberately opt-in: the replay must be configured to use
the first subsequently formed, price-reached opposing zone. Missing target,
tick size, or transaction-cost data blocks execution/performance claims.
"""
from __future__ import annotations

from typing import Mapping, Sequence

from services.pdf_strategy_engine import evaluate_pdf_candidate
from services.m15_confirmation import find_first_m15_confirmation
from backtest.pdf_trade_simulator import simulate_pending_order, summarize_results
from strategy_fidelity import timeframe_candle_close
from datetime import datetime, timezone


def _utc(value: str) -> datetime:
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def _touches(bar: Mapping, zone: Mapping) -> bool:
    return float(bar["low"]) <= float(zone["high"]) and float(bar["high"]) >= float(zone["low"])


def deduplicate_zone_candidates(candidates: Sequence[Mapping]) -> list[Mapping]:
    """Collapse repeated observations of one source zone without merging distinct zones.

    Same timeframe/direction/origin is one zone even when visual bounds drift
    between checkpoints. Across timeframes, overlapping bounds from the same
    origin and direction are one price zone. The merged envelope preserves the
    nearest conservative proximal edge.
    """
    unique = []
    for candidate in candidates:
        origin = candidate.get("origin_start")
        direction = candidate.get("direction")
        tf = candidate.get("tf")
        low, high = float(candidate["low"]), float(candidate["high"])
        match_index = None
        if origin and direction:
            for index, existing in enumerate(unique):
                if existing.get("origin_start") != origin or existing.get("direction") != direction:
                    continue
                same_timeframe_origin = existing.get("tf") == tf
                overlaps_same_origin = (
                    low <= float(existing["high"])
                    and high >= float(existing["low"])
                )
                if same_timeframe_origin or overlaps_same_origin:
                    match_index = index
                    break
        if match_index is None:
            unique.append(candidate)
            continue
        merged = dict(unique[match_index])
        merged["low"] = min(float(merged["low"]), low)
        merged["high"] = max(float(merged["high"]), high)
        candidate_close = candidate.get("origin_end_close")
        existing_close = merged.get("origin_end_close")
        if candidate_close and (
            not existing_close or _utc(candidate_close) > _utc(existing_close)
        ):
            merged["origin_end_close"] = candidate_close
            if candidate.get("origin_end"):
                merged["origin_end"] = candidate["origin_end"]
        unique[match_index] = merged
    return unique


def _target_for(zone: Mapping, candidates: Sequence[Mapping],
                execution_bars: Sequence[Mapping],
                closed_bars_by_tf: Mapping[str, Sequence[Mapping]],
                checkpoint_time: str, policy: str,
                diagnostics: list[dict] | None = None) -> Mapping | None:
    """Select the first evidenced opposing target; optionally explain every decision."""
    def record(event: str, **details) -> None:
        if diagnostics is not None:
            diagnostics.append({"event": event, **details})

    if policy != "first_reached_opposing_zone":
        record("target_search_skipped", reason="target_policy_not_enabled", policy=policy)
        return None
    origin_time = str(zone.get("origin_end") or zone["origin_start"])
    origin_close = str(zone.get("origin_end_close") or
                       timeframe_candle_close(origin_time, str(zone.get("tf", "M15"))))
    origin_dt = _utc(origin_close)
    checkpoint_dt = _utc(checkpoint_time)
    # Parse each execution candle timestamp once and reuse it for all tests.
    execution_entries = [(bar, _utc(bar["time"])) for bar in execution_bars]
    # Use closed M15 candles to resolve the actual first return within a
    # higher-timeframe candle; excluding an entire H4/H1 candle loses valid
    # path order, while using future M15 candles would create look-ahead.
    path_bars = [bar for bar, stamp_dt in execution_entries
                 if stamp_dt >= origin_dt and stamp_dt <= checkpoint_dt]
    departure_end_index = next(
        (i for i, bar in enumerate(path_bars) if not _touches(bar, zone)),
        None,
    )
    if departure_end_index is None:
        record("target_search_blocked", reason="source_zone_not_departed",
               source_direction=zone.get("direction"), checkpoint_time=checkpoint_time)
        return None
    return_index = next(
        (i for i in range(departure_end_index + 1, len(path_bars))
         if _touches(path_bars[i], zone)),
        len(path_bars),
    )
    first_return = path_bars[return_index] if return_index < len(path_bars) else None
    # Only candles in the original impulse are eligible: begin with the first
    # fully departed candle and stop before the first source-zone return.
    # Excluding the whole return candle avoids inventing intrabar OHLC order.
    departure_dt = _utc(str(path_bars[departure_end_index]["time"]))
    return_dt = _utc(str(first_return["time"])) if first_return else checkpoint_dt
    impulse_entries = [
        (bar, stamp_dt) for bar, stamp_dt in execution_entries
        if stamp_dt >= departure_dt and stamp_dt < return_dt
    ]
    return_time = str(first_return["time"]) if first_return else str(checkpoint_time)
    record("source_path_resolved", departure_time=str(path_bars[departure_end_index]["time"]),
           first_return_time=first_return.get("time") if first_return else None,
           effective_return_boundary=return_time)

    opposite = "SUPPLY" if zone["direction"] == "DEMAND" else "DEMAND"
    possible = []
    for candidate_index, candidate in enumerate(candidates):
        identity = {
            "candidate_index": candidate_index,
            "origin_start": candidate.get("origin_start"),
            "timeframe": candidate.get("tf"),
            "direction": candidate.get("direction"),
            "status": candidate.get("status"),
        }
        accepted_statuses = ("VISUAL_REVIEW_AGREED", "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED", "GEMINI_SINGLE_PROVIDER_ACCEPTED", "SINGLE_MODEL_HISTORICAL_ACCEPTED")
        if candidate.get("status") not in accepted_statuses:
            record("candidate_rejected", reason="status_not_accepted", **identity)
            continue
        if candidate.get("direction") != opposite:
            record("candidate_rejected", reason="not_opposing_direction",
                   expected_direction=opposite, **identity)
            continue
        created_open = str(candidate.get("origin_end") or candidate.get("origin_start", ""))
        if not created_open:
            record("candidate_rejected", reason="missing_origin_time", **identity)
            continue
        created_close = str(candidate.get("origin_end_close") or
                            timeframe_candle_close(created_open, str(candidate.get("tf", zone.get("tf", "M15")))))
        created_close_dt = _utc(created_close)
        if created_close_dt > checkpoint_dt:
            record("candidate_rejected", reason="created_after_checkpoint",
                   created_close=created_close, **identity)
            continue
        if zone["direction"] == "DEMAND":
            if float(candidate["low"]) <= float(zone["high"]):
                record("candidate_rejected", reason="not_beyond_source_zone",
                       **identity)
                continue
        else:
            if float(candidate["high"]) >= float(zone["low"]):
                record("candidate_rejected", reason="not_beyond_source_zone",
                       **identity)
                continue
        # The opposing zone must have been reached by price before this
        # checkpoint; otherwise it is not a previously reached destination.
        reached_times = [
            str(bar["time"]) for bar, stamp_dt in impulse_entries
            if stamp_dt >= created_close_dt
            and _touches(bar, candidate)
        ]
        if reached_times:
            first_reached_time = min(reached_times)
            possible.append((first_reached_time, candidate))
            record("candidate_accepted", reason="reached_before_source_return",
                   first_reached_time=first_reached_time, **identity)
        else:
            record("candidate_rejected", reason="not_reached_before_source_return",
                   source_return_time=first_return.get("time") if first_return else None,
                   **identity)

    # Merge only candidates that independently passed every target eligibility
    # check and were actually reached. An unreached/ineligible observation must
    # never widen a valid target zone.
    deduplicated_possible = []
    for touched_at, candidate in possible:
        match_index = None
        for index, (existing_time, existing) in enumerate(deduplicated_possible):
            same_origin = (
                candidate.get("origin_start")
                and candidate.get("origin_start") == existing.get("origin_start")
                and candidate.get("direction") == existing.get("direction")
            )
            same_timeframe_origin = same_origin and candidate.get("tf") == existing.get("tf")
            overlaps_same_origin = same_origin and (
                float(candidate["low"]) <= float(existing["high"])
                and float(candidate["high"]) >= float(existing["low"])
            )
            if same_timeframe_origin or overlaps_same_origin:
                match_index = index
                break
        if match_index is None:
            deduplicated_possible.append((touched_at, candidate))
            continue
        existing_time, existing = deduplicated_possible[match_index]
        merged = dict(existing)
        merged["low"] = min(float(existing["low"]), float(candidate["low"]))
        merged["high"] = max(float(existing["high"]), float(candidate["high"]))
        candidate_close = candidate.get("origin_end_close")
        existing_close = merged.get("origin_end_close")
        if candidate_close and (
            not existing_close or _utc(candidate_close) > _utc(existing_close)
        ):
            merged["origin_end_close"] = candidate_close
            if candidate.get("origin_end"):
                merged["origin_end"] = candidate["origin_end"]
        deduplicated_possible[match_index] = (min(existing_time, touched_at), merged)
    possible = deduplicated_possible
    if not possible:
        record("target_search_empty", reason="no_eligible_reached_candidate")
        return None
    # Reject ambiguous same-candle touches: OHLC cannot establish their order.
    by_touch = {}
    for touched_at, candidate in possible:
        by_touch.setdefault(touched_at, []).append(candidate)
    for same_bar in by_touch.values():
        bounds = {(float(item["low"]), float(item["high"])) for item in same_bar}
        if len(bounds) > 1:
            record("target_search_blocked", reason="ambiguous_same_candle_touches",
                   candidate_count=len(same_bar), touch_time=next(
                       (time for time, items in by_touch.items() if items is same_bar), None))
            return None

    # Target 1 is the first opposing zone actually reached by price. Preserve
    # that zone as the primary object for reporting/backward compatibility.
    # The complete evidenced ladder is separately price-ordered; the planner
    # uses its farthest level as the final destination and intermediate levels
    # as milestones for the agreed stop-to-entry management.
    first_touched_time = min(touched_at for touched_at, _ in possible)
    first_touched = next(item for touched_at, item in possible if touched_at == first_touched_time)
    unique_by_bounds = {
        (float(item["low"]), float(item["high"])): item for _, item in possible
    }
    if zone["direction"] == "DEMAND":
        ordered = sorted(unique_by_bounds.values(), key=lambda item: float(item["low"]))
    else:
        ordered = sorted(unique_by_bounds.values(), key=lambda item: float(item["high"]), reverse=True)
    record("target_selected", reason="first_reached_opposing_zone",
           first_reached_time=first_touched_time,
           selected_origin_start=first_touched.get("origin_start"),
           target_count=len(ordered))
    if len(ordered) == 1:
        # Keep object identity and the original candidate shape when no ladder
        # exists; one evidenced destination is not a staged trade.
        return first_touched
    destination = dict(first_touched)
    destination["target_levels"] = ordered
    destination["target_evidence"] = {
        "policy": "first_reached_opposing_zone_then_farthest_evidenced_destination",
        "first_target_origin": first_touched.get("origin_start"),
        "count": len(ordered),
        "all_reached_before_checkpoint": True,
    }
    return destination


def _atr14(bars: Sequence[Mapping], end_time: str) -> float | None:
    prior = [b for b in bars if str(b.get("time", "")) < str(end_time)][-15:]
    if len(prior) < 15:
        return None
    ranges = []
    previous_close = None
    for bar in prior:
        high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
        tr = high - low if previous_close is None else max(high-low, abs(high-previous_close), abs(low-previous_close))
        ranges.append(tr)
        previous_close = close
    return sum(ranges[-14:]) / 14


def evaluate_replay_checkpoint(*, records: Sequence[Mapping],
                               closed_bars_by_tf: Mapping[str, Sequence[Mapping]],
                               future_m15_bars: Sequence[Mapping],
                               checkpoint_time: str,
                               tick_size: float | None,
                               cost_per_side: float | None,
                               stop_buffer_min: float | None = None,
                               target_policy: str = "unresolved",
                               historical_candidate_records: Sequence[Mapping] | None = None,
                               mtf_tolerance_alpha: float = 0.0,
                               mtf_tolerance_method: str = "mean",
                               require_m15_for_all_setups: bool = False) -> list[dict]:
    """Score each agreed candidate and simulate PDF-qualified score 7-10 setups.

    closed_bars_by_tf must contain only candles closed by checkpoint_time.
    future_m15_bars is execution data; the simulator filters to bars strictly
    after checkpoint_time, preventing look-ahead.
    """
    if stop_buffer_min is not None:
        stop_buffer_min = float(stop_buffer_min)
        if not (stop_buffer_min > 0 and stop_buffer_min == stop_buffer_min and abs(stop_buffer_min) != float("inf")):
            raise ValueError("stop_buffer_min must be finite and positive")

    candidates_by_tf: dict[str, list[Mapping]] = {}
    for row in records:
        if row.get("status") in ("VISUAL_REVIEW_AGREED", "VISUAL_REVIEW_AGREED_DEPARTURE_UNRESOLVED", "GEMINI_SINGLE_PROVIDER_ACCEPTED", "SINGLE_MODEL_HISTORICAL_ACCEPTED") and row.get("direction") in ("DEMAND", "SUPPLY"):
            candidates_by_tf.setdefault(str(row["tf"]), []).append(row)

    current_candidates = [row for rows in candidates_by_tf.values() for row in rows]
    # Target discovery may use zones already observed at earlier checkpoints;
    # MTF scoring remains strictly scoped to this checkpoint to prevent leakage.
    target_candidates = list(historical_candidate_records or current_candidates)
    outcomes = []
    for row in current_candidates:
        zone = {
            "direction": row["direction"], "low": row["low"], "high": row["high"],
            "tf": str(row["tf"]),
            "departure": row["detector_departure"],
            "origin_start": row["origin_start"], "origin_end": row.get("origin_end", row["origin_start"]),
            "origin_end_close": row.get("origin_end_close"),
            "reference_candle_range": row.get("reference_candle_range"),
            "planned_entry": None,
            "planned_stop": None,
        }
        review = {
            "departure": row["review_departure"],
            "approach": row["approach"],
            "zone_readability": row["readability"],
            "confidence": row.get("review_confidence"),
            "evidence": row.get("review_evidence", ""),
            "unknown_reason": row.get("unknown_reason", ""),
            "review_independent": row.get("review_independent") is True,
            "review_status": row.get("status"),
            "zone_boundary_agreement": row.get("zone_boundary_agreement", "uncertain"),
        }
        ai_assessment = row.get("ai_assessment")
        # Target history must be drawn from candles already closed at the
        # checkpoint. future_m15_bars is strictly post-checkpoint execution
        # data and can never prove that an opposing zone was reached earlier.
        historical_m15_bars = closed_bars_by_tf.get("M15", ())
        target_diagnostics: list[dict] = []
        target = _target_for(
            zone, target_candidates, historical_m15_bars, closed_bars_by_tf,
            checkpoint_time, target_policy, diagnostics=target_diagnostics
        )
        # Preserve any already-closed confirmation as research evidence only.
        # Entries must be causal to this discovery checkpoint: find the first
        # retest/confirmation in the forward M15 window, never backdate it.
        origin_close = str(zone.get("origin_end_close") or
                           timeframe_candle_close(zone["origin_end"], str(zone["tf"])))
        checkpoint_m15_bars = tuple(closed_bars_by_tf.get("M15", ()))
        historical_confirmation = find_first_m15_confirmation(
            checkpoint_m15_bars, zone, after_time=origin_close
        )
        if historical_confirmation.get("confirmed"):
            historical_confirmation["candle_close_time"] = timeframe_candle_close(
                historical_confirmation["candle_time"], "M15"
            )
        confirmation = find_first_m15_confirmation(
            future_m15_bars, zone, after_time=checkpoint_time
        )
        if confirmation.get("confirmed"):
            confirmation["candle_close_time"] = timeframe_candle_close(
                confirmation["candle_time"], "M15"
            )
        # Backward-compatible diagnostic field: this is now the actual
        # post-checkpoint confirmation, not a research-only signal.
        later_confirmation = dict(confirmation)
        atr = _atr14(checkpoint_m15_bars, checkpoint_time)
        # Stop placement is a strategy parameter, not a transaction-cost scenario.
        # Keep it identical in baseline/stress P&L runs; cost_per_side is charged
        # only by the execution simulator. The floor is the verified full-spread
        # buffer, independent of the half-spread cost charged on each side.
        buffer_inputs = [float(x) for x in (tick_size, stop_buffer_min, (atr * 0.1 if atr else None)) if x is not None and float(x) > 0]
        stop_buffer = max(buffer_inputs) if buffer_inputs else None
        evaluation = evaluate_pdf_candidate(
            zone=zone, visual_review=review, timeframe=str(row["tf"]),
            bars_by_timeframe=closed_bars_by_tf,
            candidates_by_timeframe=candidates_by_tf,
            opposing_zone=target, tick_size=tick_size,
            confirmation=confirmation, stop_buffer=stop_buffer,
            mtf_tolerance_alpha=mtf_tolerance_alpha,
            mtf_tolerance_method=mtf_tolerance_method,
        )
        simulation = None

        # Optional safety experiment: keep score 9-10 Limit entries unchanged by default.
        # When enabled, apply the same closed-M15 confirmation and execution-R:R gate as 7-8.
        if require_m15_for_all_setups and evaluation.get("status") == "eligible" and evaluation.get("score") in (9, 10):
            expected_direction = "BUY" if row["direction"] == "DEMAND" else "SELL"
            if not confirmation or not confirmation.get("confirmed"):
                evaluation.update({"status": "incomplete", "reason": "confirmation_missing", "entry": None, "order_type": None, "entry_rule": "first_valid_closed_m15_confirmation_required"})
                evaluation["blockers"] = list(dict.fromkeys(list(evaluation.get("blockers", [])) + ["confirmation_missing"]))
            elif confirmation.get("direction") != expected_direction:
                evaluation.update({"status": "incomplete", "reason": "confirmation_direction_mismatch", "entry": None, "order_type": None})
                evaluation["blockers"] = list(dict.fromkeys(list(evaluation.get("blockers", [])) + ["confirmation_direction_mismatch"]))
            else:
                m15_entry = float(confirmation["confirmation_close"])
                stop = float(evaluation["stop"])
                target_price = float(evaluation["target"])
                execution_risk = m15_entry - stop if expected_direction == "BUY" else stop - m15_entry
                execution_reward = target_price - m15_entry if expected_direction == "BUY" else m15_entry - target_price
                execution_rr = execution_reward / execution_risk if execution_risk > 0 else -1.0
                evaluation["m15_execution_risk_reward"] = execution_rr
                evaluation["confirmation_entry"] = m15_entry
                if execution_risk <= 0 or execution_reward <= 0 or execution_rr < 2.0:
                    evaluation.update({"status": "reject", "reason": "confirmation_entry_risk_reward_below_minimum_1_2", "entry": None, "order_type": None})
                else:
                    evaluation.update({"entry": m15_entry, "order_type": "MARKET_BUY" if expected_direction == "BUY" else "MARKET_SELL", "entry_rule": "first_valid_closed_m15_confirmation_close_next_candle"})
        if evaluation.get("status") in ("eligible", "monitor"):
            if cost_per_side is None:
                simulation = {"status": "BLOCKED_COST_MODEL_MISSING"}
            else:
                is_pending = evaluation.get("order_type") in ("BUY_LIMIT", "SELL_LIMIT")
                if is_pending:
                    execution_start = checkpoint_time
                    execution_bars = future_m15_bars
                else:
                    execution_start = confirmation["candle_close_time"]
                    # Some callers provide overlapping closed-history and
                    # forward windows. Merge by candle-open timestamp so the
                    # simulator receives one strictly ordered OHLC series.
                    merged_bars = {str(bar["time"]): dict(bar) for bar in checkpoint_m15_bars}
                    for bar in future_m15_bars:
                        merged_bars.setdefault(str(bar["time"]), dict(bar))
                    execution_bars = [merged_bars[key] for key in sorted(merged_bars)]
                setup = {
                    "order_type": evaluation["order_type"],
                    "entry": evaluation["entry"],
                    "stop": evaluation["stop"],
                    "target": evaluation["target"],
                    "target_levels": evaluation.get("target_levels"),
                    "score": evaluation["score"],
                    "checkpoint_time": execution_start,
                    "entry_rule": evaluation.get("entry_rule"),
                    "require_m15_for_all_setups": require_m15_for_all_setups,
                    "m15_confirmation": confirmation,
                }
                simulation = simulate_pending_order(
                    setup=setup, bars=execution_bars, cost_per_side=cost_per_side
                )
        outcomes.append({
            "timeframe": row["tf"],
            "origin_start": row["origin_start"],
            "direction": row["direction"],
            "zone_low": row["low"],
            "zone_high": row["high"],
            "target_policy": target_policy,
            "require_m15_for_all_setups": require_m15_for_all_setups,
            "target_origin": target.get("origin_start") if target else None,
            "target_diagnostics": target_diagnostics,
            "evaluation": evaluation,
            "m15_confirmation": confirmation,
            "m15_confirmation_before_checkpoint_research_only": historical_confirmation,
            "m15_confirmation_after_checkpoint_research_only": later_confirmation,
            "ai_assessment": ai_assessment,
            "stop_buffer": stop_buffer,
            "simulation": simulation,
        })
    return outcomes


def summarize_replay_execution(outcomes: Sequence[Mapping]) -> dict:
    evaluations = [row["evaluation"] for row in outcomes]
    eligible = [row for row in outcomes if row["evaluation"].get("status") == "eligible"]
    monitor = [row for row in outcomes if row["evaluation"].get("status") == "monitor"]
    executable = eligible + monitor
    simulations = [row["simulation"] for row in executable if row.get("simulation") is not None]
    # Equity and drawdown are path-dependent: summarize closed trades in
    # actual entry chronology, with exit time as a deterministic tie-breaker.
    simulations.sort(key=lambda item: (
        str(item.get("entry_time") or "9999-12-31 23:59:59"),
        str(item.get("exit_time") or "9999-12-31 23:59:59"),
    ))
    metrics = summarize_results(simulations) if simulations else summarize_results([])
    return {
        "visual_candidates_agreed": len(outcomes),
        "complete_scores": sum(e.get("score") is not None for e in evaluations),
        "score_9_or_10": len(eligible),
        "score_7_or_8": len(monitor),
        "executable_score_7_to_10": len(executable),
        "blocker_counts": {
            blocker: sum(1 for row in evaluations if blocker in row.get("blockers", []))
            for blocker in sorted({b for row in evaluations for b in row.get("blockers", [])})
        },
        "primary_reason_counts": {
            reason: sum(1 for row in evaluations if row.get("reason") == reason)
            for reason in sorted({row.get("reason") for row in evaluations if row.get("reason")})
        },
        "m15_confirmed_setups": sum(1 for row in outcomes if row.get("m15_confirmation", {}).get("confirmed")),
        "m15_confirmation_missing": sum(1 for row in outcomes if not row.get("m15_confirmation", {}).get("confirmed")),
        "require_m15_for_all_setups": bool(outcomes and any(row.get("require_m15_for_all_setups") for row in outcomes)),
        "simulated_setups": len(simulations),
        "simulation_status_counts": {
            status: sum(1 for item in simulations if item.get("status") == status)
            for status in sorted({item.get("status", "UNKNOWN") for item in simulations})
        },
        "performance": metrics,
        "warning": (
            "Reference-feed OHLC simulation only. Not HFM execution results; "
            "no profitability claim is valid unless target policy, tick size, "
            "and transaction costs are verified for the intended instrument."
        ),
    }