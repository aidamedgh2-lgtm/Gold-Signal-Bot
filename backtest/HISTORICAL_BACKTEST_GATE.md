# Historical backtest gate — 2026-12-02

## Status: BLOCKED — the strategy has not yet produced a complete historical trade sample

### 30-day replay

- Window: 2026-11-02 through 2026-12-02 UTC; 4 checkpoints; 24 timeframe records.
- Visual review agreements: 7; no-clear-zone records: 17.
- Closed-M15 confirmations: 5; missing confirmations: 2.
- Complete six-criterion scores: 0; scores 9–10: 0; simulated setups: 0.
- No API/processing errors; 34 vision requests; quota not blocked.
- The candidates remained incomplete because no source-defined prior opposing destination was established for reward/risk.

### 60-day replay attempt

- Window: 2026-10-03 through 2026-12-02 UTC; 8 checkpoints; 48 timeframe records.
- 2 visual-review agreements and 2 M15 confirmations were recorded before the AI quota circuit breaker.
- 34 records were marked AI_QUOTA_BLOCKED after Gemini's free-tier limit of 15 generate-content requests per minute was exceeded.
- Complete six-criterion scores: 0; scores 9–10: 0; simulated setups: 0.
- This is an **incomplete replay**, not a strategy failure or success. No P/L, win rate or profitability was measured.

### Rate-limit correction

- A process-wide Gemini request throttle is being added at 5.2 seconds between uncached requests.
- Historical validation is serialized to prevent concurrent runs from sharing the Twelve Data quota.
- OpenRouter Free is removed from this validation job; Gemini second-pass fallback is disclosed rather than letting two rate-limited free providers disable each other.
- The 60-day replay must be rerun after this correction.

### Why no performance claim is possible

- No complete six-criterion score means no candidate qualified for entry.
- No established opposing destination means no source-grounded target or reward/risk score.
- GOLD_TICK_SIZE and PDF_COST_PER_SIDE were not configured; no execution-cost-adjusted P/L was computed.
- Prices came from Twelve Data XAU/USD, not HFM XAUUSDc quotes.
- Win rate, profit factor, expectancy, drawdown and net R are **not measured**.

## Required evidence before promotion to live alerts

1. Complete the 60-day/8-checkpoint chronological visual replay after the Gemini pacing correction.
2. Establish at least some complete six-criterion scores with a prior opposing destination and mathematically valid R:R.
3. Inspect unusually wide zones and all agreed candidates against the original PDF examples.
4. Establish HFM XAUUSDc point size, spread/commission and slippage before net execution simulation.
5. Keep ambiguous target ordering unresolved when one OHLC candle touches multiple distinct opposing zones.
6. Run all regression tests and a final historical replay after any source-fidelity correction.

## Current runtime safety

The new PDF engine is not enabled in the scheduled live Telegram workflow. No broker order execution is present. Keep production alerts unchanged until the historical gate and separate live-alert integration are validated.
