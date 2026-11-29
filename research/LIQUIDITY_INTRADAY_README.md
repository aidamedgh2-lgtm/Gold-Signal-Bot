# Liquidity intraday research engine

This branch contains an isolated research implementation. It is not imported by the production bot, sends no Telegram messages, and cannot place broker orders.

## Input format
The automated workflow downloads paginated Twelve Data XAU/USD 5-minute spot OHLC, then resamples complete buckets into M5, M15, H1, H4. The standalone runner can also accept your own four CSV files. Each must have columns `time,open,high,low,close`. **time is the candle close timestamp in UTC**, including a timezone (for example `2026-01-02T10:15:00Z`). Bars must be strictly chronological. Do not mix symbols or providers across files.

## Run the historical A/B replay
From the repository root:
```bash
python research/run_backtest.py --m5 data/XAUUSD_M5.csv --m15 data/XAUUSD_M15.csv --h1 data/XAUUSD_H1.csv --h4 data/XAUUSD_H4.csv --cost-per-side 0.175 --min-net-rr 2.0 --out research-output
```
Twelve Data's spot OHLC endpoint does not include historical bid/ask spread or volume. The workflow uses an explicit 0.25 USD full-spread assumption plus 0.05 USD-per-side slippage. This is not HFM XAUUSDc execution data. The runner writes `report.json` and `trades.csv`.

## Implemented model
- UTC OHLC validation and intraday gap audit.
- Confirmed 3-left/3-right pivots; no pivot becomes usable before the third right-side candle closes.
- Equal pivot liquidity, swing BSL/SSL, completed UTC prior-day/prior-week highs/lows.
- Level expiry/invalidation and one sweep per level identifier.
- H4 confirmed swing regime; H1 demand/supply zone candidate using a fixed body impulse threshold (1.5 x preceding 20-bar median body), last opposing candle within six bars.
- M15 H1-zone interaction and confirmed structure shift; B records a sweep/reclaim and waits up to four M15 bars for the later structure-shift close.
- M5 completed engulfing confirmation within 60 minutes after M15 structure shift; regime, zone and broken structure must remain valid. Entry is next M5 open.
- Stop-first same-candle ambiguity, daily cutoff, two-trade cap, net R metrics.
- A/B comparison on identical input data, chronological 60/20/20 windows, and 1.0x/1.5x/2.0x transaction-cost sensitivity.

## Limitations and research integrity
- The code assumes close-time timestamps. Verify the source export semantics before running; if provider timestamps are candle-open times, convert them correctly before use.
- The cost input is an explicit spread and slippage assumption, not a verified HFM historical spread series. Results are not HFM XAUUSDc execution results.
- The current engine is a deterministic proxy model, not order-book data; BSL/SSL are price-level proxies, not observed resting stops.
- Historical data is downloaded at workflow runtime from Twelve Data. Provider data is XAU/USD spot, not the user's HFM XAUUSDc feed; volume is not supplied and is not used.
- The 100-trade holdout target is a reporting threshold, not a rule to relax strategy conditions.
- Fundamental/news filter is not enabled because a verified timestamped historical event calendar is not bundled.
- CI success proves only that code and unit tests execute. It does not establish profitability.
- Do not connect this branch to the live bot, Telegram, broker, or production workflow without separate review and explicit approval.

CI verification target includes the A/B runner and integration tests.

## Exact model and report outputs
- **H4:** bullish only when the latest two confirmed swing highs and lows are both rising; bearish only when both are falling. Otherwise no trade.
- **H1:** last opposing candle before a close-through impulse; impulse body must be at least 1.5 times the median body of the preceding 20 completed H1 candles. Search back at most six candles for the opposing candle. A zone is invalid after an H1 close through its distal boundary.
- **M15:** price must overlap an active H1 zone. Model B records an opposing-side sweep/reclaim, then requires a later close through the latest already-confirmed local pivot within four M15 bars. A trend change, zone invalidation or expiry cancels the pending setup.
- **Liquidity:** confirmed pivots use 3 left/3 right candles; equal highs/lows use 5–60 bars separation and a tolerance of 0.10 times the preceding 20-bar median range. Sweep penetration is 0.05 times that median range. Levels expire after 5 trading days or invalidate after a close beyond the level.
- **M5:** wait up to 60 minutes after the M15 structure shift for a completed engulfing candle with close in the directional quartile. H4 direction, H1 zone and broken M15 structure must remain valid. Entry is the next M5 candle open. Stop is beyond the sweep extreme (B) or zone boundary (A), plus a 0.05 median-range buffer. Target is the nearest eligible opposing liquidity level that meets minimum net RR 1:2 after modeled costs; nearer pools that fail the RR filter are not selected.
- **Execution:** one open position at a time, at most two entries per UTC day, no overnight position, stop-first when both stop and target occur in one candle, adverse gap-through stop fill, and end-of-data liquidation.
- **A/B:** A is the technical control without a mandatory sweep; B adds mandatory sweep/reclaim. Both use the same data, time windows, structure and execution assumptions.
- **Validation:** chronological 60% development / 20% validation / 20% holdout. The report includes exact split timestamps, trade count, win rate, profit factor, expectancy in R, net R, maximum drawdown in R, average holding time, long/short breakdown, monthly breakdown, and 1.0x/1.5x/2.0x cost sensitivity. A and B holdout counts are assessed separately; a holdout below 100 trades is marked insufficient.

## Risk model
The research report records an assumption of 0.5% account risk per trade and 1.5% daily loss limit (3R), with a two-trade daily cap. This is an R-normalized research simulation: it does **not** calculate HFM lot sizes, account-currency PnL, margin, or broker-specific commission. Do not treat these percentages as live sizing instructions.

## One-year historical snapshot (superseded by the two-year benchmark below)
Data window: 2025-10-30 00:00 UTC to 2026-10-30 00:00 UTC, Twelve Data XAU/USD spot. Candle counts: 101,983 M5; 33,989 M15; 8,492 H1; 2,108 H4.

| Split | Model | Trades | Win rate | Profit factor | Expectancy | Net R |
|---|---|---:|---:|---:|---:|---:|
| Development | A — no mandatory sweep | 23 | 39.13% | 1.4886 | +0.2085R | +4.7965R |
| Development | B — mandatory sweep | 25 | 40.00% | 1.1678 | +0.0879R | +2.1976R |
| Validation | A — no mandatory sweep | 9 | 44.44% | 1.8985 | +0.3067R | +2.7600R |
| Validation | B — mandatory sweep | 8 | 37.50% | 1.2868 | +0.1893R | +1.5146R |
| Holdout | A — no mandatory sweep | 7 | 42.86% | 1.7769 | +0.2629R | +1.8405R |
| Holdout | B — mandatory sweep | 10 | 20.00% | 0.6070 | -0.2960R | -2.9603R |

**Interpretation:** A outperformed B in the untouched historical holdout. B's mandatory sweep requirement did not improve results in this sample. Both holdouts are far below the 100-trade target (A: 7; B: 10), so neither is statistically established. A is only a candidate for demo forward testing; neither model is approved for live use.

Full-period cost sensitivity:
- A: PF 1.6159 / 1.5992 / 1.6541 at 1.0x / 1.5x / 2.0x modeled costs.
- B: PF 1.0290 / 1.0073 / 0.9533 at the same cost multipliers.

The benchmark assumes 0.25 USD full spread plus 0.05 USD-per-side slippage. It does not include verified HFM historical spread, commission, account-currency PnL or lot sizing. The data is XAU/USD spot, not HFM XAUUSDc. No consolidated global gold volume is available or used. Fundamental/news filtering is disabled pending a verified historical calendar.

## Test status
The latest deterministic CI suite contains 45 tests. The historical A/B workflow is separate and uploads the report, trade ledger and input candles as a GitHub Actions artifact.

## Two-year benchmark (latest rerun: 2026-11-29)

Data window: 2024-10-30 00:00 UTC to 2026-10-30 00:00 UTC, Twelve Data XAU/USD spot. Candle counts: 178,560 M5; 59,124 M15; 14,565 H1; 3,450 H4.

| Split | Model | Trades | Win rate | Profit factor | Expectancy | Net R | Max DD |
|---|---|---:|---:|---:|---:|---:|---:|
| Development | A — no mandatory sweep | 42 | 40.48% | 0.6250 | -0.1718R | -7.2154R | 7.8143R |
| Development | B — mandatory sweep | 48 | 35.42% | 0.7001 | -0.1818R | -8.7266R | 10.5513R |
| Validation | A — no mandatory sweep | 19 | 31.58% | 1.3189 | +0.1424R | +2.7049R | 4.3255R |
| Validation | B — mandatory sweep | 16 | 31.25% | 0.9009 | -0.0594R | -0.9508R | 4.2352R |
| Holdout | A — no mandatory sweep | 13 | 53.85% | 2.7901 | +0.4956R | +6.4424R | 2.2504R |
| Holdout | B — mandatory sweep | 14 | 35.71% | 1.3252 | +0.1993R | +2.7895R | 4.4924R |

**Full-period fixed-signal cost stress** freezes the exact signal sample after applying the base-cost net-RR filter at the actual next-bar open, then changes only modeled costs:

| Cost multiplier | Model | Trades | Profit factor | Expectancy | Net R | Max DD |
|---|---|---:|---:|---:|---:|---:|
| 1.0x | A | 74 | 1.0617 | +0.0261R | +1.9318R | 12.0644R |
| 1.5x | A | 74 | 1.0349 | +0.0150R | +1.1104R | 12.6788R |
| 2.0x | A | 74 | 1.0089 | +0.0039R | +0.2890R | 13.2931R |
| 1.0x | B | 78 | 0.8543 | -0.0883R | -6.8879R | 10.9352R |
| 1.5x | B | 78 | 0.8215 | -0.1111R | -8.6639R | 12.3163R |
| 2.0x | B | 78 | 0.7905 | -0.1338R | -10.4399R | 13.6973R |

The report also contains a separate **cost-aware selection** analysis that recalculates eligibility at each cost multiplier. Its trade set changes, so it must not be interpreted as a pure fixed-sample cost stress test.

**Interpretation:** Model B is rejected by this comparison: it loses across the full period and has negative development and validation expectancy. Model A is the better research baseline but is not validated: its development period is materially negative, full-period PF is only 1.0617, and its 2.0x-cost expectancy is nearly zero. Although the holdout is positive, it contains only 13 A trades and 14 B trades versus the 100-trade target. Neither strategy is approved for live use.

The dataset still has provider gaps (553 M5 intraday gaps, totaling about 321 hours in the coverage audit). Costs remain assumptions, not HFM measurements. The historical feed is XAU/USD spot, not HFM XAUUSDc; no verified news filter, consolidated gold volume, broker commission, lot sizing, or account-currency PnL is included. Keep this branch research-only.
