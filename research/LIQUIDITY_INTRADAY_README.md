# Liquidity intraday research engine

Isolated deterministic research only. The engine is not imported by bot.py and has no Telegram or broker execution side effects.

Run `python -m py_compile research/liquidity_intraday.py tests/test_liquidity_intraday.py` and `python -m unittest discover -s tests -p 'test_liquidity_intraday.py' -v`.

The research foundation includes UTC OHLC validation, confirmed pivots, equal pivot pools, swing-derived BSL/SSL, completed UTC session levels, sweep/reclaim predicates, level expiry/invalidation and one-sweep state, H4 regime, H1 zone candidates with fixed impulse threshold, engulfing confirmation, directional RR, next-bar execution, stop-first ambiguity, intraday cutoff, daily limits, metrics and chronological split.

This is not yet an end-to-end multi-timeframe A/B backtest. The orchestration, input data loader, data coverage audit, cost sensitivity and actual historical test still must be implemented before performance claims.
CI rerun after normalizing the import line.

Fixture correction for completed session levels and structure-shift close-through.

Session-level fixture now asserts both prior completed sessions (four high/low levels).
