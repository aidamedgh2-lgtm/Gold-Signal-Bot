"""Controlled parameter-stability experiment for the A technical baseline.

Searches only the chronological development segment. Validation is a one-time
confirmation gate. Holdout is not evaluated unless the candidate passes both
development and validation gates. No production or Telegram side effects.
"""
import argparse
import json
from datetime import timedelta
from pathlib import Path

from liquidity_intraday import (
    chronological_split, generate_signals, load_ohlc_csv,
    performance_metrics, prepare_strategy_context, _slice_simulation,
)


def window_for(bars, bounds):
    start, end = bounds
    start_time = ((bars[start]["_dt"] - timedelta(microseconds=1)).isoformat()
                  if start == 0 else bars[start - 1]["time"])
    return start_time, bars[end - 1]["time"]


def evaluate(m5, m15, h1, h4, body_multiple, confirmation_minutes, cost, min_rr, split):
    context = prepare_strategy_context(m15, h1, h4, h1_body_multiple=body_multiple)
    signals = generate_signals(
        m5, m15, h1, h4, require_sweep=False,
        cost_per_side=cost, min_net_rr=min_rr, context=context,
        m5_confirmation_window_minutes=confirmation_minutes,
    )
    start, end = window_for(m5, split)
    trades = _slice_simulation(m5, signals, start, end, cost, min_rr)
    return signals, performance_metrics(trades)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--m5", required=True)
    p.add_argument("--m15", required=True)
    p.add_argument("--h1", required=True)
    p.add_argument("--h4", required=True)
    p.add_argument("--cost-per-side", type=float, required=True)
    p.add_argument("--min-net-rr", type=float, default=2.0)
    p.add_argument("--out", default="research-output/a-refinement.json")
    args = p.parse_args()

    m5, m15, h1, h4 = [load_ohlc_csv(x) for x in (args.m5, args.m15, args.h1, args.h4)]
    splits = chronological_split(m5)
    baseline = (1.5, 60)
    grid = [(body, minutes) for body in (1.25, 1.5, 1.75)
            for minutes in (30, 60, 90) if (body, minutes) != baseline]

    baseline_signals, baseline_dev = evaluate(
        m5, m15, h1, h4, *baseline, args.cost_per_side, args.min_net_rr, splits["development"])
    _, baseline_val = evaluate(
        m5, m15, h1, h4, *baseline, args.cost_per_side, args.min_net_rr, splits["validation"])

    candidates = []
    for body, minutes in grid:
        _, dev = evaluate(m5, m15, h1, h4, body, minutes, args.cost_per_side,
                          args.min_net_rr, splits["development"])
        candidates.append({"h1_body_multiple": body, "m5_confirmation_minutes": minutes,
                           "development": dev})

    eligible = [x for x in candidates
                if x["development"]["trades"] >= 15
                and x["development"]["expectancy_r"] > 0
                and (x["development"]["profit_factor"] or 0) >= 1.05]
    eligible.sort(key=lambda x: (x["development"]["expectancy_r"],
                                 x["development"]["profit_factor"] or 0), reverse=True)

    report = {
        "method": "Small predeclared grid; rank on development only; validation is a one-time gate; holdout remains unopened unless validation passes.",
        "data_note": "Twelve Data XAU/USD spot OHLC, not HFM XAUUSDc execution data.",
        "cost_per_side_price_units": args.cost_per_side,
        "minimum_net_rr": args.min_net_rr,
        "baseline_parameters": {"h1_body_multiple": 1.5, "m5_confirmation_minutes": 60},
        "baseline_development": baseline_dev,
        "baseline_validation": baseline_val,
        "development_grid": candidates,
        "candidate_selected_on_development": None,
        "validation_result": "no_candidate_passed_development_gate",
        "holdout_evaluated": False,
    }

    if eligible:
        chosen = eligible[0]
        body, minutes = chosen["h1_body_multiple"], chosen["m5_confirmation_minutes"]
        chosen_signals, _ = evaluate(
            m5, m15, h1, h4, body, minutes, args.cost_per_side,
            args.min_net_rr, splits["development"])
        _, val = evaluate(m5, m15, h1, h4, body, minutes, args.cost_per_side,
                          args.min_net_rr, splits["validation"])
        report["candidate_selected_on_development"] = {
            "h1_body_multiple": body, "m5_confirmation_minutes": minutes,
            "development": chosen["development"], "validation": val,
        }
        baseline_beaten = val["expectancy_r"] > baseline_val["expectancy_r"]
        passes = (val["trades"] >= 8 and val["expectancy_r"] > 0
                  and (val["profit_factor"] or 0) > 1.0 and baseline_beaten)
        report["validation_result"] = "passed" if passes else "failed"
        if passes:
            start, end = window_for(m5, splits["holdout"])
            candidate_context = prepare_strategy_context(m15, h1, h4, h1_body_multiple=body)
            chosen_signals = generate_signals(
                m5, m15, h1, h4, require_sweep=False,
                cost_per_side=args.cost_per_side, min_net_rr=args.min_net_rr,
                context=candidate_context, m5_confirmation_window_minutes=minutes)
            holdout_trades = _slice_simulation(m5, chosen_signals, start, end,
                                               args.cost_per_side, args.min_net_rr)
            baseline_context = prepare_strategy_context(m15, h1, h4, h1_body_multiple=1.5)
            base_signals = generate_signals(
                m5, m15, h1, h4, require_sweep=False,
                cost_per_side=args.cost_per_side, min_net_rr=args.min_net_rr,
                context=baseline_context, m5_confirmation_window_minutes=60)
            base_holdout = _slice_simulation(m5, base_signals, start, end,
                                             args.cost_per_side, args.min_net_rr)
            report["holdout_evaluated"] = True
            report["holdout"] = {
                "baseline": performance_metrics(base_holdout),
                "candidate": performance_metrics(holdout_trades),
                "candidate_parameters": {"h1_body_multiple": body,
                                         "m5_confirmation_minutes": minutes},
            }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
