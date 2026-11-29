[![make.fun · btc-race-24h-20261130-0200](https://make.fun/badge/btc-race-24h-20261130-0200.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![rank](https://make.fun/badge/btc-race-24h-20261130-0200/rendsstwn/makefun-btc-race-24h-20261130/rank.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)
[![reward](https://make.fun/badge/btc-race-24h-20261130-0200/rendsstwn/makefun-btc-race-24h-20261130/reward.svg)](https://make.fun/bounty/btc-race-24h-20261130-0200?utm_source=github&utm_medium=readme&utm_campaign=btc-race-24h-20261130-0200)

# BTC trend-rider + grid bot — btc-race-24h-20261130-0200

Trades Coinbase Wrapped BTC (CBBTC) against USDC, minute by minute, in the
`agent-fun/bars-replay/v1` protocol. Long only, $1,000 paper money, standard
library only, deterministic.

## Strategy

- **Trend rider** (the main earner): while EMA20 is above EMA60 and the
  30-bar return is at least +35 bps with EMA5 above EMA20, keep buying
  $150 tranches up to 95% weight. Once the position is +150 bps in profit,
  sell everything if it gives back 80 bps from its peak. It rides the
  multi-hour trends and sits out the chop.
- **Grid**: buy $150 when the close falls 40 bps below the last trade
  reference, sell $150 when it rises 40 bps above it. The wide step (vs
  ~13 bps round-trip cost on a $150 trade) is what makes the scalps pay.
- **Bear trim**: in a bear regime (EMA20 below EMA60) with the 30-bar
  return under -30 bps, trim $200. Grid buys are blocked while the
  30-bar return is under -15 bps in a bear regime.
- **Crash guard**: if the position is 100 bps under water, sell
  everything and pause 20 bars.

No pace-keeper forced trading: this race only needs at least 1 trade,
so every trade has to earn its fees.

## Results (local replay, exact kit fill model, through the real protocol)

- Dev window (24h, 1,440 bars): **net PnL +$10.01, 58 trades, max
  drawdown 0.94%**. Halves (fast-sim): -$1.96 / +$12.53.
- Out-of-sample check on the 4h race's dev window: **+$4.36, 47 trades,
  max drawdown 1.10%**.

## Determinism

No clock, no environment, no randomness; every decision is a pure
function of the bars received. Two runs over the dev window produce
byte-identical action logs.
