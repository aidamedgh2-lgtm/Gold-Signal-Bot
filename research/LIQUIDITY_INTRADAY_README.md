# Liquidity intraday research engine

This branch contains an isolated research implementation. It is not imported by the production bot, sends no Telegram messages, and cannot place broker orders.

## Input format
The automated workflow downloads paginated Twelve Data XAU/USD 5-minute spot OHLC, then resamples complete buckets into M5, M15, H1, H4. The standalone runner can also accept your own four CSV files. Each must have columns `time,open,high,low,close`. **time is the candle close timestamp in UTC**, including a timezone (for example `2026-01-02T10:15:00Z`). Bars must be strictly chronological. Do not mix symbols or providers across files.

## Run the historical A/B replay
From the repository root:
```bash
python research/run_backtest.py --m5 data/XAUUSD_M5.csv --m15 data/XAUUSD_M15.csv --h1 data/XAUUSD_H1.csv --h4 data/XAUUSD_H4.csv --cost-per-side 0.20 --min-net-rr 2.0 --out research-output
```
Twelve Data's spot OHLC endpoint does not include historical bid/ask spread or volume. The workflow uses an explicit 0.25 USD full-spread assumption plus 0.05 USD-per-side slippage. This is not HFM XAUUSDc execution data. The runner writes `report.json` and `trades.csv`.

## Implemented model
- UTC OHLC validation and intraday gap audit.
- Confirmed 3-left/3-right pivots; no pivot becomes usable before the third right-side candle closes.
- Equal pivot liquidity, swing BSL/SSL, completed UTC prior-day/prior-week highs/lows.
- Level expiry/invalidation and one sweep per level identifier.
- H4 confirmed swing regime; H1 demand/supply zone candidate using a fixed body impulse threshold (1.5 x preceding 20-bar median body), last opposing candle within six bars.
- M15 zone interaction and confirmed structure shift; B model additionally requires sweep/reclaim.
- M5 completed engulfing confirmation; signal candle must close before next M5 open entry.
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
- **M15:** price must overlap an active H1 zone and close through the latest already-confirmed local pivot in the H4 direction. Model B additionally requires an opposing-side liquidity sweep/reclaim on the M15 close.
- **Liquidity:** confirmed pivots use 3 left/3 right candles; equal highs/lows use 5–60 bars separation and a tolerance of 0.10 times the preceding 20-bar median range. Sweep penetration is 0.05 times that median range. Levels expire after 5 trading days or invalidate after a close beyond the level.
- **M5:** completed engulfing candle with close in the directional quartile. Entry is the next M5 candle open. Stop is beyond the sweep extreme (B) or zone boundary (A), plus a 0.05 median-range buffer. Target is the nearest eligible opposing liquidity level that meets minimum net RR 1:2 after modeled costs; nearer pools that fail the RR filter are not selected.
- **Execution:** one open position at a time, at most two entries per UTC day, no overnight position, stop-first when both stop and target occur in one candle, adverse gap-through stop fill, and end-of-data liquidation.
- **A/B:** A is the technical control without a mandatory sweep; B adds mandatory sweep/reclaim. Both use the same data, time windows, structure and execution assumptions.
- **Validation:** chronological 60% development / 20% validation / 20% holdout. The report includes trade count, win rate, profit factor, expectancy in R, net R, maximum drawdown in R, average holding time, long/short breakdown, monthly breakdown, and 1.0x/1.5x/2.0x cost sensitivity. A holdout below 100 trades is marked insufficient; rules are not relaxed to increase the count.

## Risk model
The research report records an assumption of 0.5% account risk per trade and 1.5% daily loss limit (3R), with a two-trade daily cap. This is an R-normalized research simulation: it does **not** calculate HFM lot sizes, account-currency PnL, margin, or broker-specific commission. Do not treat these percentages as live sizing instructions.
