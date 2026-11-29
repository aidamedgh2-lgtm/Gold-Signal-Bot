# Liquidity intraday research engine

This directory contains an isolated, deterministic research implementation. It is not imported by `bot.py`, does not send Telegram messages, and cannot place broker orders.

## Current implementation
- Strict UTC timestamp and OHLC validation.
- Confirmed 3-left/3-right swing pivots with explicit availability index.
- Equal-pivot grouping and pivot-derived BSL/SSL price proxies.
- Closed-candle sweep/reclaim detection with a median-range penetration buffer.
- H4 confirmed-swing regime classification.
- H1 supply/demand zone candidate detection using a fixed impulse rule: body >= 1.5 times the median body of the preceding 20 completed bars, and the last opposing candle within six bars.
- M5 engulfing predicates with close in the directional quartile.
- Directional net reward/risk calculation, next-bar-open execution simulator, stop-first same-candle handling, daily trade cap, daily loss guard, intraday cutoff, and end-of-data liquidation.
- Basic performance metrics and chronological 60/20/20 split boundaries.

## Test
Run:
```bash
python -m py_compile research/liquidity_intraday.py tests/test_liquidity_intraday.py
python -m unittest discover -s tests -p 'test_liquidity_intraday.py' -v
```

## Important status
The current commit is an engine foundation, not yet a complete end-to-end A/B backtest. The multi-timeframe signal orchestrator, CSV data loader, session-based prior-day/week levels, one-sweep-per-level lifecycle/retest logic, missing-interval audit, transaction-cost sensitivity runner, and historical data acquisition remain to be implemented and tested before any strategy performance claim. Do not connect it to the live workflow.

Latest test correction: the test suite checks directional stop placement and distinguishes a daily cutoff from a final-data liquidation.

The final-bar test now expects an explicit end-of-data liquidation.

Additional research helpers now cover completed UTC session levels, expiry/invalidation, one-sweep-per-level state, and confirmed-pivot structure shifts.
