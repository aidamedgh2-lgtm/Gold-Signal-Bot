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
- H1 zone: last opposite candle before an impulse that closes through a previously confirmed H1 swing level. Zone bounds are that candle's full high/low. Impulse threshold must be fixed and unit-tested in the implementation before any historical run; no subjective visual grading.
- M15: price must interact with an eligible H1 zone, sweep opposing-side liquidity, reclaim the swept level on close, then close through the most recent confirmed local structure level in the trade direction.
- M5: after the M15 confirmation, require a completed engulfing candle in the trade direction. Body must cover the previous candle body; close must be in the upper quartile for BUY or lower quartile for SELL.
- Entry: next M5 candle open, never the signal candle close.
- Stop: beyond the sweep extreme plus a predeclared execution buffer. No fabricated fixed-point stop.
- Target: nearest opposing eligible liquidity level. Reject if net reward/risk after modeled costs is below 2.0.
- Maximum holding period: intraday only; close any remaining position at the end of the configured UTC trading day. One position at a time; max 2 trades/day.

## Test variants (ablation)
A. Technical control: H4 regime + H1 zone + M15 structure + M5 engulfing, no mandatory sweep.
B. Liquidity model: same rules plus mandatory M15 sweep/reclaim.
C. Liquidity + event-risk filter only if a timestamped historical high-impact US economic calendar is available and its release timestamps are verified. Otherwise C is explicitly not tested; do not infer historical news from current calendars.

## Backtest integrity
- Use a continuous candle-by-candle replay, not spaced checkpoints.
- Use chronological 60/20/20 development/validation/holdout split.
- No future candles for pivots, zones, liquidity, HTF mapping, or signal decisions.
- If SL and TP are both touched in the same candle, count SL first.
- Model spread, commission, and slippage using documented provider/broker assumptions; if reliable historical costs are unavailable, report gross and cost-adjusted sensitivity separately and label the assumption.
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
