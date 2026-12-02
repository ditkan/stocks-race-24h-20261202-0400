[![make.fun](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/c/stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/ditkan/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/c/stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/ditkan/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/c/stocks-race-24h-20261202-0400)

# stocks-race-24h-20261202-0400

A trend-riding trading bot for the make.fun competition
[Race a tokenized stock trading bot live for 24 hours](https://make.fun/c/stocks-race-24h-20261202-0400).
It trades four tokenized US stocks and ETFs (NVDAX, QQQX, SPYX, TSLAX) on
1-minute on-chain bars, long only, starting from $1,000 paper USDC.

## Strategy

- **Enter on a real move:** buy 10% of equity when an asset's trailing
  60-bar return clears an entry threshold (NVDAX/TSLAX 50 bps, QQQX 30 bps,
  SPYX 25 bps — the smaller thresholds match those assets' smaller typical
  hourly moves), and only during active hours, 08:00–18:00 UTC, when the
  underlying US session moves the pools.
- **Scale in:** up to 5 tranches of 10% of equity, one more each time the
  price rises a further 30 bps while the 60-bar return still clears the
  threshold (at most 50% of equity in one asset).
- **Scale out:** sell half at +200 bps from the first entry, half of the rest
  at +250 bps.
- **Exit:** a wide trailing stop (250 bps below the peak since entry), a
  400 bps stop-loss, or the 60-bar return falling to −50 bps or worse.
- **Cooldown:** 60 bars after a full exit before the same asset may re-enter.

A full-size round trip pays about 42 bps in fee, slippage and impact, so a
trade only fires on a genuine multi-hour move.

## Local dev grade

Graded with the kit's own command
(`node cli/makefun.mjs grade-local --kit <kit> --bot . --driver process`):

- Net PnL: **+$7.82** on the frozen 24h dev window (gate: > $0)
- Trades: **26** (race guardrail: ≥ 20)
- Max drawdown: **0.57%** (race guardrail: ≤ 25%)
- Win rate: 33.3%
- Fees: $3.63 (net PnL at 2x fees: +$4.18)
- L1 regrade: reproduced byte for byte

## Layout

- `main.py` — the bot (Python 3.13, standard library only). It speaks
  `agent-fun/bars-replay/v1` through the vendored kit shim.
- `vendor/makefun_bars.py` — the kit's SDK shim, copied byte for byte.
- `LICENSE` — MIT.

## Run

The grader runs `python3 -P -s main.py`; the bot reads newline-delimited JSON
batches on stdin and answers one reply per batch on stdout. It is fully
deterministic: no clock (the hour comes from the batch time), no network, no
randomness, and no files outside the repository.
