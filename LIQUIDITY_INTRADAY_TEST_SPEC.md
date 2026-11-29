# Balanced XAU/USD Intraday — Liquidity Research Specification (v1)

Status: isolated research branch; alert-only; no merge to main and no live execution.

## Objective
Test whether an objectively defined liquidity-sweep requirement improves a balanced intraday XAU/USD setup. This is a research specification, not a claim of profitability.

## Data and timeframe
- Primary instrument: XAU/USD spot candles from the configured provider.
- Required bars: M5, M15, H1, H4 with timestamps in UTC.
- Every timeframe bar must be fully closed before it can be used.
- Higher-timeframe bars must be aggregated from lower-timeframe data or sourced with verified close timestamps.
- Spot XAU/USD has no consolidated global exchange volume. Do not label tick volume as global volume or use it as proof of resting liquidity.
- Historical results from Twelve Data are provider-specific and must not be represented as HFM XAUUSDc execution results.

## Deterministic liquidity map
1. Confirmed swing high/low: a pivot with 3 completed bars on each side. It becomes available only after the third right-side bar closes.
2. Equal highs/lows: two confirmed swing highs/lows separated by at least 5 bars and no more than 60 M15 bars; price difference <= 0.10 × the median M15 high-low range of the preceding 20 completed bars. Keep the component levels and their timestamps.
3. Prior-day and prior-week high/low: calculate from completed UTC daily/weekly sessions only. Current incomplete session levels are excluded from this first test.
4. Liquidity level expires after 5 trading days or when invalidated by a completed close beyond the level by more than the same tolerance.
5. BSL = confirmed swing/equal highs and prior highs. SSL = confirmed swing/equal lows and prior lows. These are price-based proxies, not observed order-book stops.

## Sweep definition
- Bullish SSL sweep: an M15 candle trades below an eligible SSL level by at least 0.05 × the median range of the preceding 20 completed M15 bars, then closes back above the level.
- Bearish BSL sweep: an M15 candle trades above an eligible BSL level by the same buffer, then closes back below the level.
- One level can trigger at most one sweep event until a new confirmed retest/rebuild occurs.
- Sweep is recorded only after the M15 candle closes. No intrabar look-ahead.

## Market structure and entry
- H4 regime: confirmed swing structure; bullish = last two confirmed swing highs and lows both rising; bearish = both falling; otherwise range/unknown and no trade in v1.
- H1 zone: last opposite candle within the preceding six completed H1 bars before an impulse that closes through a previously confirmed H1 swing level. Zone bounds are that candle's full high/low. Impulse body must be >= 1.5 times the median body of the preceding 20 completed H1 bars. The zone is invalidated only after a completed H1 close beyond its distal boundary. No subjective visual grading.
- M15: price must interact with an active H1 zone. For model B, record an opposing-side liquidity sweep/reclaim on a completed M15 candle, then wait up to four subsequent M15 bars for a later close through the latest already-confirmed local structure pivot in the H4 direction. The sweep and structure-shift close are separate sequential events; they need not occur on the same candle. The pending setup expires after four bars, an H4 direction change, or H1 zone invalidation.
- M5: after the M15 structure-shift close, wait up to 60 minutes for a completed engulfing candle in the trade direction. Body must cover the previous candle body; close must be in the upper quartile for BUY or lower quartile for SELL. The H4 regime, H1 zone and broken M15 structure must remain valid at the M5 confirmation close.
- Entry: next M5 candle open, never the signal candle close.
- Stop: beyond the sweep extreme plus a predeclared execution buffer. No fabricated fixed-point stop.
- Target: nearest eligible opposing liquidity level that meets net reward/risk >= 2.0 after modeled costs. Ignore nearer internal pools that fail the RR filter; reject the setup if no eligible pool meets the threshold.
- Maximum holding period: intraday only; close any remaining position at the end of the UTC day. One position at a time; max 2 trades/day. Research risk assumptions are 0.5% per trade and a 1.5% daily loss cap (3R), but the engine reports R only and does not calculate HFM lot sizes.

## Test variants (ablation)
A. Technical control: H4 regime + H1 zone + M15 structure + M5 engulfing, no mandatory sweep.
B. Liquidity model: same rules plus mandatory M15 sweep/reclaim.
C. Liquidity + event-risk filter only if a timestamped historical high-impact US economic calendar is available and its release timestamps are verified. Otherwise C is explicitly not tested; do not infer historical news from current calendars.

## Backtest integrity
- Use a continuous candle-by-candle replay, not spaced checkpoints.
- Use chronological 60/20/20 development/validation/holdout split.
- No future candles for pivots, zones, liquidity, HTF mapping, or signal decisions.
- If SL and TP are both touched in the same candle, count SL first.
- Model spread, commission, and slippage using documented provider/broker assumptions; if reliable historical costs are unavailable, report cost sensitivity and label the assumption. Current benchmark uses a 0.25 USD full-spread assumption plus 0.05 USD-per-side slippage (0.175 USD per side). It is not measured HFM spread or commission.
- Report requested/actual date coverage, candle counts per timeframe, missing intervals, data provider, and symbol.
- Report trade count, win rate, profit factor, expectancy in R, max drawdown, average holding time, long/short split, monthly results, and costs.
- Compare A vs B on the same timestamps and data. Report whether B improves expectancy/quality while preserving a usable trade sample.
- Minimum sample target: 100 closed trades in the untouched holdout if available. If not, report insufficient sample; do not relax rules after seeing holdout results.
- Unit tests must cover pivot confirmation timing, equal-high/low tolerance, sweep/reclaim, level expiry, no-lookahead, next-bar entry, same-bar stop/target ambiguity, and daily cutoff.

## Explicit limitations
- A successful CI run proves code/tests execute, not that the strategy is profitable.
- OHLC-derived liquidity is a proxy; without order-book data it cannot prove where stop orders actually reside.
- Do not add AI-generated discretionary scoring. AI may audit rule-to-code fidelity and summarize discrepancies only.
- Do not alter the existing strategy, live workflow, Telegram behavior, secrets, or main branch.


## Prior one-year benchmark snapshot (2026-11-29; superseded by the two-year rerun below)
- Data: Twelve Data XAU/USD spot, 2025-10-30 00:00 UTC through 2026-10-30 00:00 UTC; 101,983 M5, 33,989 M15, 8,492 H1 and 2,108 H4 bars. This is not HFM XAUUSDc execution data.
- Chronological windows: development 2025-10-30 00:05 to 2026-06-10 08:30 UTC; validation 2026-06-10 08:30 to 2026-08-20 04:15 UTC; holdout 2026-08-20 04:15 to 2026-10-30 00:00 UTC.
- Holdout A (no mandatory sweep): 7 trades, 42.86% wins, PF 1.7769, expectancy +0.2629R, net +1.8405R.
- Holdout B (mandatory sweep): 10 trades, 20.00% wins, PF 0.6070, expectancy -0.2960R, net -2.9603R.
- Neither holdout reaches the 100-trade sample target. A is the better research candidate; B is not supported by this holdout. These small samples do not justify live deployment.
- Fundamental/news filter C remains untested because no verified historical event calendar is included.

## Latest two-year benchmark rerun (2026-11-29)

- Data: Twelve Data XAU/USD spot, 2024-10-30 00:00 UTC through 2026-10-30 00:00 UTC; 178,560 M5, 59,124 M15, 14,565 H1 and 3,450 H4 bars.
- Development: A 42 trades, PF 0.6250, expectancy -0.1718R, net -7.2154R; B 48 trades, PF 0.7001, expectancy -0.1818R, net -8.7266R.
- Validation: A 19 trades, PF 1.3189, expectancy +0.1424R, net +2.7049R; B 16 trades, PF 0.9009, expectancy -0.0594R, net -0.9508R.
- Holdout: A 13 trades, PF 2.7901, expectancy +0.4956R, net +6.4424R; B 14 trades, PF 1.3252, expectancy +0.1993R, net +2.7895R.
- Both holdouts remain insufficient against the 100-trade target (A: 13; B: 14). The positive holdout results are not statistically sufficient to approve either model.
- Full-period baseline at modeled costs: A 74 trades, 40.54% wins, PF 1.0617, expectancy +0.0261R, net +1.9318R, max drawdown 12.0644R. B 78 trades, 34.62% wins, PF 0.8543, expectancy -0.0883R, net -6.8879R, max drawdown 10.9352R.
- Fixed-signal cost stress (same base-cost eligible signal sample, eligibility frozen at actual next-bar open):
  - A: 1.0x PF 1.0617 / net +1.9318R; 1.5x PF 1.0349 / net +1.1104R; 2.0x PF 1.0089 / net +0.2890R.
  - B: 1.0x PF 0.8543 / net -6.8879R; 1.5x PF 0.8215 / net -8.6639R; 2.0x PF 0.7905 / net -10.4399R.
- Cost-aware selection is reported separately because it changes trade eligibility at each multiplier and is not a fixed-sample cost stress.
- Conclusion: B is not supported and should not be used. A is the better research baseline but has weak full-period expectancy, a negative development window and near-zero expectancy at 2x modeled costs. No live deployment.
- Data limitations remain: Twelve Data spot feed, not HFM XAUUSDc; 553 M5 intraday gaps totaling about 321 hours; spread and slippage are assumptions; no verified historical news calendar, consolidated global gold volume, HFM commissions, lot sizing or account-currency PnL.
- Latest deterministic CI suite: 45 unit tests passed. Historical A/B workflow: successful. This verifies execution and reproducibility, not profitability.
