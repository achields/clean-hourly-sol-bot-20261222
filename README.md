# Clean Hourly SOL Bot — Breakout with Trailing Stop

Paper money only: buys confirmed hourly breakouts, trails the stop behind.

![competition](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998.svg)
![rank](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/achields/clean-hourly-sol-bot-20261222/rank.svg)
![reward](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/achields/clean-hourly-sol-bot-20261222/reward.svg)

Entry for the [Clean Hourly Solana Paper Bot Benchmark on make.fun](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998).
Paper money only; deterministic; no network access; no real funds.

## Strategy

Donchian channel breakouts across the seven-symbol hourly universe
(FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF), long only:

- Entry when a close breaks the highest close of the previous 16 bars,
  sits above the 12-bar EMA, 6-bar momentum is positive, and the average
  hourly range is below 2% (no chasing exhaustion spikes).
- Candidates ranked by momentum per unit of hourly range; at most four
  positions. Sizing is staged: 17% of equity starter, one add-on up to
  the 24% cap on +1.8% follow-through.
- Exits: trailing stop at 2.2x average hourly range (floored at 2.8%)
  below the peak close, hard -4.5% stop, 30-bar time stop, and a 40%
  partial take-profit at +4.5%. Stopped-out symbols cool down 2 bars.
- A late momentum probe guarantees the minimum-trade guardrail if no
  clean breakout appears in a sideways tape.

## Layout

- `main.py` — the bot (Python 3.13, standard library only).
- `vendor/makefun_bars.py` — the make.fun bars-replay SDK shim from the
  competition kit, vendored unchanged.

Orders decided on a bar fill at the next bar's open; the harness flattens
open positions at the end of the window.

## Local dev result

Graded with the kit's `grade-local` on the published dev window:
net PnL **-115.58 USDC** on 10,000 USDC paper capital, 27 trades, max
drawdown 3.26%, versus buy-and-hold at **-869.34 USDC** (max drawdown
10.92%). Guardrails (at least 8 trades, drawdown at most 25%) pass.
