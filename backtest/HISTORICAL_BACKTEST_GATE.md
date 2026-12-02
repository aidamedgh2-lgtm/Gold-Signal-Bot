# Historical backtest gate — 2026-12-02

## Status: BLOCKED — historical replay ran, but no complete strategy-qualified trade was established

### Completed 30-day chronological replay

- Window: 2026-11-02 through 2026-12-02 UTC.
- Checkpoints: 4.
- Timeframes: MN1, W1, D1, H4, H1, M15.
- Records: 24.
- Visual review agreements: 7.
- No-clear-zone records: 17.
- M15 confirmations: 5; missing confirmations: 2.
- Complete six-criterion scores: 0.
- Scores 9–10: 0.
- Simulated setups: 0.
- API/processing errors: 0.
- Vision requests: 34; quota not blocked.

The workflow succeeded technically, but that is **not** evidence that the strategy passed. Every agreed candidate remained incomplete because the replay could not establish a source-defined prior opposing destination zone for its reward/risk calculation. Some candidates also had unresolved D1/H4 duration classifications where the two frames fell on opposite sides of the PDF's four-candle threshold.

### Why no performance claim is possible

- No complete six-criterion score means no candidate qualified for entry.
- No opposing destination means no source-grounded target or reward/risk score.
- GOLD_TICK_SIZE and PDF_COST_PER_SIDE were not configured; no execution-cost-adjusted P/L was computed.
- Prices came from Twelve Data XAU/USD, not HFM XAUUSDc quotes.
- Therefore win rate, profit factor, expectancy, drawdown and net R are **not measured**; they must not be reported as zero-performance results or inferred from the workflow's green status.

## Required evidence before promotion to live alerts

1. Run a longer chronological replay with more checkpoints and verify whether opposing destination zones are found without look-ahead.
2. Inspect every agreed candidate's chart, especially unusually wide monthly zones, against the original PDF examples.
3. Confirm the D1/H4 duration rule at threshold boundaries; only matching point classifications resolve the criterion.
4. Establish the intended HFM XAUUSDc point size, spread/commission and slippage before net execution simulation.
5. Keep ambiguous target ordering unresolved when one OHLC candle touches multiple distinct opposing zones.
6. Run all regression tests and a final historical replay after any source-fidelity correction.

## Current runtime safety

The new PDF engine is not yet enabled in the scheduled live Telegram workflow. No broker order execution is present. Keep the existing production workflow unchanged until the historical gate and the separate live-alert integration are validated.
