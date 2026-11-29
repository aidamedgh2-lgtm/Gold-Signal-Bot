# Liquidity intraday research engine

This branch contains an isolated research implementation. It is not imported by the production bot, sends no Telegram messages, and cannot place broker orders.

## Input format
The automated workflow downloads Dukascopy XAUUSD BID/ASK M1 candles and resamples them into four CSV files: M5, M15, H1, H4. The standalone runner can also accept your own four CSV files. Each must have columns `time,open,high,low,close`. **time is the candle close timestamp in UTC**, including a timezone (for example `2026-01-02T10:15:00Z`). Bars must be strictly chronological. Do not mix symbols or providers across files.

## Run the historical A/B replay
From the repository root:
```bash
python research/run_backtest.py --m5 data/XAUUSD_M5.csv --m15 data/XAUUSD_M15.csv --h1 data/XAUUSD_H1.csv --h4 data/XAUUSD_H4.csv --cost-per-side 0.20 --min-net-rr 2.0 --out research-output
```
The automated workflow uses Dukascopy BID M1 candles. If paired ASK M1 candles are available, it estimates the median full spread from open/close differences; otherwise it uses an explicit 0.25 USD full-spread fallback. It adds 0.05 USD-per-side slippage. This is a sensitivity assumption, not HFM XAUUSDc execution data. The runner writes `report.json` and `trades.csv`.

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
- The cost input is a Dukascopy candle-derived spread proxy (or explicit fallback) plus an explicit slippage assumption, not a verified HFM historical spread series. Results are not HFM XAUUSDc execution results.
- The current engine is a deterministic proxy model, not order-book data; BSL/SSL are price-level proxies, not observed resting stops.
- Historical data is downloaded at workflow runtime from Dukascopy. Provider data is XAUUSD spot, not the user's HFM XAUUSDc feed.
- The 100-trade holdout target is a reporting threshold, not a rule to relax strategy conditions.
- Fundamental/news filter is not enabled because a verified timestamped historical event calendar is not bundled.
- CI success proves only that code and unit tests execute. It does not establish profitability.
- Do not connect this branch to the live bot, Telegram, broker, or production workflow without separate review and explicit approval.

CI verification target includes the A/B runner and integration tests.
