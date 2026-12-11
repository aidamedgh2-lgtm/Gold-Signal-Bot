# Strategy contract — original Supply & Demand PDF

Source: user's original 143-page PDF, «المضغوط (1).pdf». See [STRATEGY_REFERENCE.md](STRATEGY_REFERENCE.md), which is injected into the AI vision prompt. The PDF remains authoritative.

## Six criteria (10 points total)

| Criterion | Maximum | Rule |
|---|---:|---|
| Departure shape | 2 | Horizontal/sideways 0; smooth diagonal about 45° = 1; steep/near-vertical about 70–90° = 2 |
| Reward/risk | 2 | Stop beyond departure zone; reconstruct opposing zones reached along the original impulse as staged targets; score RR against the farthest prior destination, not an arbitrary or merely nearest zone. 3:1=2, 2:1=1, 1:1=0 |
| Big picture / MTF | 2 | Start at largest frame and compare same approximate zone on successive smaller frames. 3+ ordered hierarchical matches=2; 2=1; 1=0 |
| Zone visits | 2 | Fresh/unvisited or first return=2; second return=1; third or later=0 |
| Time inside/touching zone | 1 | Count touching/inside candles on D1 and H4; <=4=1; >=5=0 |
| Approach shape | 1 | Rocket-like impulsive return with the source's 7/8 path analogy=1; diagonal or sideways=0 |

## Decision thresholds
- 9–10: the PDF calls this a pending-order candidate when all six criteria and price levels are established. For this bot, the user's later M15 confirmation override changes execution timing: enter at the first valid confirmation candle close, not with a pre-confirmation limit order.
- 7–8: monitor; wait for price action, correction, or retest. 8 is not a pending-order threshold.
- 0–6: no entry under this method.
- Any unknown criterion means no final total or trade recommendation.
- Reconstruct target 1/2/3 only from opposing zones actually reached during the original impulse before the first return to the source zone. The farthest evidenced destination is the final RR target. Never fabricate missing intermediate zones or relabel fewer than three evidenced levels as three.
- The PDF example moves the stop to entry after target 1. This is staged trade management, not an additional scoring point; do not claim staged-trade performance until the simulator models it.

## Fidelity constraints
- Departure and approach are separate visual judgments.
- Prefer a different AI provider for the second-pass review. If it fails, a second call to the detector provider may be used only as a disclosed fallback; record the actual provider/model and never label that fallback independent. If all review providers fail, the candidate remains unresolved.
- The PDF's final approach examples mention a path resembling 7 or 8 and a rapid reaction after touch. Its exact geometry is not formally defined, so AI must use uncertainty rather than inventing a numeric rule.
- The big-picture section describes a reaction of at least 100 instrument points in one candle on touch. This is contextual evidence within the existing MTF criterion, not a seventh score item; do not convert it to a gold-price threshold until the broker's point size is verified.
- Consecutive candles in one continuous touch are one visit.
- Fresh/unvisited and first return receive 2 visit points.
- Duration counts zone-touching candles, not base-formation candles.
- Do not substitute ATR/OHLC proxies for visual judgments.
- Do not use arbitrary R-multiple targets; the target is the opposing destination reached by the first move.
- The PDF itself does not require M15 confirmation; the user has explicitly approved a separate closed-M15 confirmation gate that accepts multiple objective price-action patterns (not Engulfing alone). It is mandatory before entry, but it is not a seventh scoring criterion and adds no points.
- The PDF does not fully specify numerical zone thickness, a universal entry point within the zone, or how to reconcile conflicting D1/H4 duration counts. Mark these unknown.
- No EMA/RSI/ICT rule may replace or veto the six criteria.

## Runtime boundaries
- Twelve Data remains the market-data source; Telegram remains the notification channel.
- No broker order execution.
- GitHub Actions schedules are best-effort, not guaranteed always-on 24/5 monitoring.
- Keep trade signals gated until zone detection and all six criteria pass criterion-level golden-case validation.

## Visual calibration example from the source PDF
Pages 81–88 show an EURAUD Demand example analyzed MN1 → W1 → D1. The author drops MN1 when the zone is not clearly drawable, then uses approximate W1/D1 alignment, waits for the return, and describes an initial reaction of about 100 instrument points followed by roughly 600 points overall. This is a flexible visual reference, not a mandatory template or a guaranteed outcome. Do not require every candidate to reproduce the same timeframe stack, geometry, candle sequence, point reaction, or extension. Do not award points merely for resembling the example; score all six criteria from each candidate's own evidence. The example does not establish a complete six-criterion score or validated entry/stop/target.

