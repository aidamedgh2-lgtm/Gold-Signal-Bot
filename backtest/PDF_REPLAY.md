# PDF historical replay

The visual replay connects independently agreed candidate zones to the
six-criterion PDF scorer and a conservative confirmation-close market-entry simulator.

## Explicit configuration

- `PDF_TARGET_POLICY=unresolved`: safe default; no opposing target is guessed.
- `PDF_TARGET_POLICY=first_reached_opposing_zone`: opt-in rule selecting the first later opposing zone that price demonstrably reached before the checkpoint.
- `GOLD_TICK_SIZE`: required verified quote tick size for the instrument being evaluated.
- `PDF_COST_PER_SIDE`: required adverse transaction cost per side, expressed in XAU/USD quote-price units.

Missing inputs leave the candidate unscored or unsimulated. No default spread,
commission, slippage, or broker tick size is invented.

## Execution assumptions

- Candidate discovery and scoring use only candles closed by each checkpoint.
- Entry is the close of the first valid closed-M15 confirmation candle; only candles strictly after that confirmation candle resolve stop/target.
- The simulator assumes stop-first when stop and target are both touched in one candle.
- Results use Twelve Data XAU/USD reference prices, not HFM XAUUSDc execution quotes.
- Each candidate is simulated independently; portfolio overlap and account sizing
  are not modeled.
- This workflow is research-only: no Telegram alerts and no broker orders.

The output `visual_replay_results/execution.json` contains
candidate evaluations, simulation outcomes, and aggregate statistics.
