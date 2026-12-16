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


def deduplicate_zone_candidates(candidates: Sequence[Mapping]) -> list[Mapping]:
    """Keep the first observation of a zone across checkpoints without merging bounds.

    Only an explicit checkpoint change for the same timeframe/direction/origin
    is treated as a repeated observation. Distinct zones and same-checkpoint
    candidates remain separate.
    """
    unique = []
    first_checkpoint_by_zone = {}
    for candidate in candidates:
        checkpoint = candidate.get("checkpoint")
        identity = (candidate.get("tf"), candidate.get("direction"), candidate.get("origin_start"))
        if checkpoint is not None and identity in first_checkpoint_by_zone:
            if first_checkpoint_by_zone[identity] != checkpoint:
                continue
        elif checkpoint is not None:
            first_checkpoint_by_zone[identity] = checkpoint
        unique.append(candidate)
    return unique


def _target_for(zone: Mapping, candidates: Sequence[Mapping],
                execution_bars: Sequence[Mapping],
                closed_bars_by_tf: Mapping[str, Sequence[Mapping]],
                checkpoint_time: str, policy: str,
                diagnostics: list[dict] | None = None,
                allow_single_model: bool = False) -> Mapping | None:
    """Compatibility wrapper around the one shared live/replay target selector."""
    if policy != "first_reached_opposing_zone":
        if diagnostics is not None:
            diagnostics.append({
                "event": "target_search_skipped",
                "reason": "target_policy_not_enabled",
                "policy": policy,
            })
        return None
    from services.pdf_target_selection import choose_prior_opposing_destination

    path_by_tf = dict(closed_bars_by_tf)
    path_by_tf["M15"] = execution_bars
    return choose_prior_opposing_destination(
        zone,
        candidates,
        path_by_tf,
        checkpoint_time=checkpoint_time,
        allow_single_model=allow_single_model,
        diagnostics=diagnostics,
    )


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
                               require_m15_for_all_setups: bool = False,
                               allow_single_model_targets: bool = False) -> list[dict]:
    """Score each agreed candidate and simulate PDF-qualified score 7-10 setups.

    closed_bars_by_tf must contain only candles closed by checkpoint_time.
    future_m15_bars is execution data; the simulator filters to bars strictly
    after checkpoint_time, preventing look-ahead.
    """
    if stop_buffer_min is not None:
        stop_buffer_min = float(stop_buffer_min)
        if not (stop_buffer_min > 0 and stop_buffer_min == stop_buffer_min and abs(stop_buffer_min) != float("inf")):
            raise ValueError("stop_buffer_min must be finite and positive")

    accepted_source_statuses = {"VISUAL_REVIEW_AGREED"}
    if allow_single_model_targets:
        accepted_source_statuses.update({"GEMINI_SINGLE_PROVIDER_ACCEPTED", "SINGLE_MODEL_HISTORICAL_ACCEPTED"})
    candidates_by_tf: dict[str, list[Mapping]] = {}
    for row in records:
        if row.get("status") in accepted_source_statuses and row.get("direction") in ("DEMAND", "SUPPLY"):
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
            checkpoint_time, target_policy, diagnostics=target_diagnostics,
            allow_single_model=allow_single_model_targets,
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