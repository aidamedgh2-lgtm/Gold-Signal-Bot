"""Fail-closed orchestration of the PDF's unchanged six criteria."""
from __future__ import annotations
from typing import Mapping,Sequence
from strategy_fidelity import approach_points,count_zone_visits,duration_points_by_timeframe,matching_lower_timeframes,visit_points
from services.pdf_trade_planner import score_pdf_zone
from strategy_fidelity import timeframe_candle_close
from datetime import datetime, timezone

def _utc(value:str):
    stamp=datetime.fromisoformat(str(value).replace("Z","+00:00"))
    if stamp.tzinfo is None: stamp=stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)

def _origin_index(bars:Sequence[Mapping],origin_time:str)->int:
    found=[i for i,b in enumerate(bars) if b.get("time")==origin_time]
    if len(found)!=1: raise ValueError("origin candle must occur exactly once")
    return found[0]

def _evaluate_pdf_candidate_core(*,zone:Mapping,visual_review:Mapping,timeframe:str,
 bars_by_timeframe:Mapping[str,Sequence[Mapping]],candidates_by_timeframe:Mapping[str,Sequence[Mapping]],
 opposing_zone:Mapping|None,tick_size:float|None,confirmation:Mapping|None=None,stop_buffer:float|None=None,
 mtf_tolerance_alpha:float=0.0,mtf_tolerance_method:str="mean")->dict:
    # Gemini's explicitly accepted same-provider assessment is usable in
    # this replay, while its provenance remains non-independent.
    gemini_single_provider = visual_review.get("review_status") == "GEMINI_SINGLE_PROVIDER_ACCEPTED"
    single_model_historical = visual_review.get("review_status") == "SINGLE_MODEL_HISTORICAL_ACCEPTED"
    if visual_review.get("review_independent") is not True and not (gemini_single_provider or single_model_historical):
        return {"status":"incomplete","reason":"independent_visual_review_missing","score":None}
    boundary_ok = (
        visual_review.get("zone_boundary_agreement") == "agree"
        or (single_model_historical and visual_review.get("zone_boundary_agreement") == "single_model_only")
    )
    if not boundary_ok: return {"status":"incomplete","reason":"zone_boundary_unresolved","score":None}
    if visual_review.get("zone_readability")!="clear": return {"status":"incomplete","reason":"zone_not_visually_clear","score":None}
    if visual_review.get("departure")!=zone.get("departure"): return {"status":"incomplete","reason":"visual_departure_disagreement","score":None}
    if visual_review.get("departure") in ("sideways","uncertain"): return {"status":"rejected","reason":"non_directional_departure","score":None}
    approach_resolved = visual_review.get("approach") in ("fast", "diagonal", "sideways")
    # Preserve the strict-mode fail-closed order. In explicitly labelled
    # single-model historical mode, continue computing evidenced target/R:R
    # and other criteria while leaving approach null and trade eligibility blocked.
    if not approach_resolved and not single_model_historical:
        return {"status":"incomplete","reason":"approach_unresolved","score":None}
    if not opposing_zone: return {"status":"incomplete","reason":"prior_opposing_destination_missing","score":None}
    if stop_buffer is None:
        return {"status":"incomplete","reason":"positive_stop_buffer_missing","score":None}
    expected_direction = "BUY" if zone.get("direction") == "DEMAND" else "SELL"
    try:
        buffer_value = float(stop_buffer)
        if not (buffer_value > 0 and buffer_value == buffer_value and abs(buffer_value) != float("inf")):
            raise ValueError("stop buffer must be finite and positive")
        if tick_size is not None:
            tick_value = float(tick_size)
            if not (tick_value > 0 and tick_value == tick_value and abs(tick_value) != float("inf")):
                raise ValueError("tick size must be finite and positive")
            if buffer_value < tick_value:
                raise ValueError("stop buffer cannot be smaller than one verified tick")
    except (KeyError, TypeError, ValueError):
        return {"status":"incomplete","reason":"invalid_stop_buffer","score":None}
    required=("D1","H4",timeframe)
    if any(tf not in bars_by_timeframe or not bars_by_timeframe[tf] for tf in required):
        return {"status":"incomplete","reason":"required_timeframe_history_missing","score":None}
    try:
        origin_end_index=_origin_index(bars_by_timeframe[timeframe],zone.get("origin_end") or zone["origin_start"])
        visits=count_zone_visits(bars_by_timeframe[timeframe],float(zone["low"]),float(zone["high"]),origin_end_index)
        # Visit counting starts after the final base candle and waits for a
        # separate, fully non-overlapping candle to prove initial departure.
        origin_end=zone.get("origin_end") or zone["origin_start"]
        origin_close=zone.get("origin_end_close") or timeframe_candle_close(origin_end,timeframe)
        origin_close_dt=_utc(origin_close)
        d1=[b for b in bars_by_timeframe["D1"] if _utc(b.get("time",""))>=origin_close_dt]
        h4=[b for b in bars_by_timeframe["H4"] if _utc(b.get("time",""))>=origin_close_dt]
        duration=duration_points_by_timeframe(d1,h4,float(zone["low"]),float(zone["high"]))
        mtf=matching_lower_timeframes(timeframe,zone,candidates_by_timeframe,
          tolerance_alpha=mtf_tolerance_alpha,tolerance_method=mtf_tolerance_method)
        if duration["score"] is None:
            return {"status":"incomplete","reason":"d1_h4_duration_disagreement_or_missing_bars","score":None,"visits":visits,"duration":duration,"mtf":mtf}
        low,high=float(zone["low"]),float(zone["high"])
        proximal_entry = high if zone["direction"]=="DEMAND" else low
        stop=low-buffer_value if zone["direction"]=="DEMAND" else high+buffer_value
        inputs={"direction":zone["direction"],"low":low,"high":high,
          "departure_points":2 if visual_review["departure"]=="sharp" else 1,
          "mtf_points":mtf["points"],"visit_points":visit_points(visits),
          "approach_points":approach_points(visual_review.get("approach")),"visits":visits,
          "duration_d1":duration["d1_count"],"duration_h4":duration["h4_count"],
          "planned_entry":proximal_entry,"planned_stop":stop}
        plan=score_pdf_zone(inputs,opposing_zone)
        if not approach_resolved and plan.get("status") == "incomplete":
            plan.setdefault("reason", "approach_unresolved")
        result={**plan,"timeframe":timeframe,"zone":{"low":low,"high":high,"direction":zone["direction"],"origin_start":zone["origin_start"],"origin_end":zone.get("origin_end",zone["origin_start"]),"origin_end_close":origin_close},
          "visual_review":dict(visual_review),"confirmation":dict(confirmation or {}),"stop_buffer":buffer_value,
          "mtf":mtf,"visits":visits,"duration":duration,"criteria_source":"unchanged six-criterion PDF rubric"}
        if plan.get("status")=="eligible":
            result.update({"entry":proximal_entry,"order_type":"BUY_LIMIT" if expected_direction=="BUY" else "SELL_LIMIT",
                           "entry_rule":"proximal_edge_pending_order"})
            return result
        if plan.get("status")!="monitor":
            return result
        if not confirmation or not confirmation.get("confirmed"):
            return {**result,"status":"incomplete","reason":"confirmation_missing","entry":None,"order_type":None,
                    "entry_rule":"first_closed_m15_confirmation_required"}
        if confirmation.get("direction") != expected_direction:
            return {**result,"status":"incomplete","reason":"confirmation_direction_mismatch","entry":None,"order_type":None}
        try:
            confirmation_close=float(confirmation["confirmation_close"])
            if not (confirmation_close==confirmation_close and abs(confirmation_close)!=float("inf")):
                raise ValueError("confirmation close must be finite")
        except (KeyError,TypeError,ValueError):
            return {**result,"status":"incomplete","reason":"invalid_confirmation","entry":None,"order_type":None}
        target=float(plan["target"])
        execution_risk=(confirmation_close-stop) if expected_direction=="BUY" else (stop-confirmation_close)
        execution_reward=(target-confirmation_close) if expected_direction=="BUY" else (confirmation_close-target)
        execution_rr=execution_reward/execution_risk if execution_risk>0 else -1.0
        if execution_risk<=0 or execution_reward<=0 or execution_rr<2.0:
            return {**result,"status":"reject","reason":"confirmation_entry_risk_reward_below_minimum_1_2",
                    "confirmation_entry":confirmation_close,"execution_risk_reward":execution_rr,"entry":None,"order_type":None}
        result.update({"entry":confirmation_close,"confirmation_entry":confirmation_close,"execution_risk_reward":execution_rr,
          "order_type":"MARKET_BUY" if expected_direction=="BUY" else "MARKET_SELL",
          "entry_rule":"first_valid_closed_m15_confirmation_close_next_candle"})
        return result
    except (KeyError,TypeError,ValueError) as exc:
        return {"status":"incomplete","reason":f"invalid_or_missing_input: {exc}","score":None}


def evaluate_pdf_candidate(*, zone: Mapping, visual_review: Mapping, timeframe: str,
                           bars_by_timeframe: Mapping[str, Sequence[Mapping]],
                           candidates_by_timeframe: Mapping[str, Sequence[Mapping]],
                           opposing_zone: Mapping | None, tick_size: float | None,
                           confirmation: Mapping | None = None,
                           stop_buffer: float | None = None,
                           mtf_tolerance_alpha: float = 0.0,
                           mtf_tolerance_method: str = "mean") -> dict:
    """Keep fail-closed eligibility while reporting all visible blockers.

    The primary reason remains backward compatible; blockers exposes other
    independent missing inputs hidden by the core evaluator's early returns.
    This is diagnostic only and never relaxes trade eligibility.
    """
    result = _evaluate_pdf_candidate_core(
        zone=zone, visual_review=visual_review, timeframe=timeframe,
        bars_by_timeframe=bars_by_timeframe,
        candidates_by_timeframe=candidates_by_timeframe,
        opposing_zone=opposing_zone, tick_size=tick_size,
        confirmation=confirmation, stop_buffer=stop_buffer,
        mtf_tolerance_alpha=mtf_tolerance_alpha,
        mtf_tolerance_method=mtf_tolerance_method,
    )
    blockers = []
    gemini_single_provider = visual_review.get("review_status") == "GEMINI_SINGLE_PROVIDER_ACCEPTED"
    single_model_historical = visual_review.get("review_status") == "SINGLE_MODEL_HISTORICAL_ACCEPTED"
    if visual_review.get("review_independent") is not True and not (gemini_single_provider or single_model_historical):
        blockers.append("independent_visual_review_missing")
    boundary_ok = (
        visual_review.get("zone_boundary_agreement") == "agree"
        or (single_model_historical and visual_review.get("zone_boundary_agreement") == "single_model_only")
    )
    if not boundary_ok: blockers.append("zone_boundary_unresolved")
    if visual_review.get("zone_readability") != "clear": blockers.append("zone_not_visually_clear")
    if visual_review.get("departure") != zone.get("departure"): blockers.append("visual_departure_disagreement")
    if visual_review.get("departure") in ("sideways", "uncertain"): blockers.append("non_directional_departure")
    if visual_review.get("approach") not in ("fast", "diagonal", "sideways"): blockers.append("approach_unresolved")
    if opposing_zone is None: blockers.append("prior_opposing_destination_missing")
    if result.get("score") is not None and 7 <= result.get("score", 0) <= 8:
        if not confirmation or not confirmation.get("confirmed"):
            blockers.append("confirmation_missing")
        elif confirmation.get("direction") != ("BUY" if zone.get("direction") == "DEMAND" else "SELL"):
            blockers.append("confirmation_direction_mismatch")
    if stop_buffer is None: blockers.append("positive_stop_buffer_missing")
    if any(tf not in bars_by_timeframe or not bars_by_timeframe[tf] for tf in ("D1", "H4", timeframe)):
        blockers.append("required_timeframe_history_missing")
    if result.get("reason") in ("d1_h4_duration_disagreement_or_missing_bars", "diagonal_zone_requires_sharp_lower_timeframe_confirmation", "no_matching_lower_timeframe_zone"):
        blockers.append(result["reason"])
    if result.get("status") == "incomplete" and not blockers:
        blockers.append(result.get("reason", "unknown_incomplete_reason"))
    result["blockers"] = list(dict.fromkeys(blockers))
    result["primary_blocker"] = result.get("reason")
    return result
