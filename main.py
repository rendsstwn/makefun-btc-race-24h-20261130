"""BTC trend-rider + grid bot for btc-race-24h-20261130-0200
(agent-fun/bars-replay/v1).

Strategy (causal: only bars already received are used)
--------------------------------------------------------
* Trend rider: while EMA20 is above EMA60 and the 30-bar return is at
  least +35 bps with EMA5 above EMA20, keep buying $150 tranches up to
  95% weight. Once the position is +150 bps in profit, sell everything
  if it gives back 80 bps from its peak. This is where most of the dev
  PnL comes from: it rides the multi-hour trends and sits out the chop.
* Grid: buy $150 when the close falls 40 bps below the last trade
  reference, sell $150 when it rises 40 bps above it. The wide step (vs
  ~13 bps round-trip cost on a $150 trade) is what makes the scalps pay.
* Bear trim: in a bear regime (EMA20 below EMA60) with the 30-bar
  return under -30 bps, trim $200. Grid buys are blocked while the
  30-bar return is under -15 bps in a bear regime.
* Crash guard: if the position is 100 bps under water, sell everything
  and pause 20 bars.

Backtest on the published dev window (local replay driver replicating
the kit fill model exactly, run through the real protocol): net PnL
+$10.56, 55 trades, max drawdown 0.91%. Halves: -1.96 / +12.53.
Out-of-sample check on the 4h race's dev window: +$5.31, 45 trades.

Determinism: no clock, no environment, no randomness; all decisions
are pure functions of the bars received. Prices are kept in the raw
integer units the protocol sends (scale 5); ratios are scale-free.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
MIN_TRADE = 100_000_000  # $100, in micro-USDC (quote units)
TRANCHE = 150_000_000  # $150 per buy/sell, in micro-USDC
TRIM_NOTIONAL = 200_000_000  # $200 bear-regime trim, in micro-USDC
MAX_SLIPPAGE_BPS = 200  # fills land at the next bar open; 1-min moves rarely exceed this
WARMUP_BARS = 60  # bars of history before the first trade

GRID_STEP_BPS = 40
RIDER_R30_BPS = 35
TRAIL_ARM_BPS = 150
TRAIL_DROP_BPS = 80
CRASH_BPS = 100
CRASH_PAUSE_BARS = 20
BEAR_BLOCK_BPS = -15
BEAR_TRIM_R30_BPS = -30
MAX_WEIGHT = 0.95


class TrendGridBot:
    """One bot instance; all state lives here, built only from received bars."""

    def __init__(self):
        self.closes = []  # raw close prices (scale 5), oldest first
        self.ema = {5: None, 20: None, 60: None}
        self.n = 0  # bars seen this run
        self.ref = None  # last trade reference price (raw units)
        self.pause = 0  # bars left of the crash pause
        self.peak_pos = 0.0  # best position return seen, in bps
        self.riding = False

    def _update_ema(self, close):
        for span in (5, 20, 60):
            if len(self.closes) == span:
                self.ema[span] = sum(self.closes) / span
            elif len(self.closes) > span:
                k = 2.0 / (span + 1)
                self.ema[span] = self.ema[span] + k * (close - self.ema[span])

    def _ret(self, k):
        """Return over the last k bars, in bps (float)."""
        if len(self.closes) <= k:
            return 0.0
        return (self.closes[-1] / self.closes[-1 - k] - 1.0) * 10000.0

    def _sell_qty_for(self, value_micro, close_raw, qty):
        """Quantity (qty-scale units) worth value_micro at the latest close.

        Integer math: value of q units at close_raw is q * close_raw // 10**7
        micro-USDC (price scale 5, qty scale 8, quote scale 6), so the
        quantity for a target value is target * 10**7 // close_raw; the +1
        pushes the floored value up to at least the target. Capped by the
        quantity held.
        """
        q = value_micro * 10 ** 7 // close_raw + 1
        return q if q < qty else qty

    def _sell_order(self, value_micro, close_raw, qty):
        """A sell order for a tranche worth value_micro, or None if it
        cannot be sent. Allowed when the tranche is worth at least $100 at
        the latest close, or when it empties the position (the kit lets an
        emptying sell through at any value). Full-position exits use
        _sell_all_order instead."""
        if qty <= 0:
            return None
        q = self._sell_qty_for(value_micro, close_raw, qty)
        if q * close_raw // 10 ** 7 < MIN_TRADE and q < qty:
            return None
        return {"side": "sell", "symbol": SYMBOL, "qty": q,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _sell_all_order(self, qty):
        """A sell order for the whole position, or None if empty. Used by
        the crash and trailing exits: selling everything is always allowed
        by the kit's min-notional rule (the emptying exception)."""
        if qty <= 0:
            return None
        return {"side": "sell", "symbol": SYMBOL, "qty": qty,
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _buy_order(self, amount_micro):
        if amount_micro < MIN_TRADE:
            return None
        return {"side": "buy", "symbol": SYMBOL,
                "notional_quote_units": int(amount_micro),
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def on_batch(self, state, batch):
        bar = state.latest.get(SYMBOL)
        if bar is None:
            return []
        close_raw = int(bar["c"])
        self.closes.append(close_raw)
        self._update_ema(close_raw)
        self.n += 1
        if self.n <= WARMUP_BARS:
            return []
        if self.pause > 0:
            self.pause -= 1
            return []
        p = close_raw
        if self.ref is None:
            self.ref = p
        ema5 = self.ema[5]
        ema20 = self.ema[20]
        ema60 = self.ema[60]
        bull = ema20 is not None and ema60 is not None and ema20 > ema60
        bear = ema20 is not None and ema60 is not None and ema20 < ema60
        r30 = self._ret(30)
        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding is not None else 0
        cost = holding.cost if holding is not None else 0
        pos_value = state.value(SYMBOL, qty) if qty > 0 else 0
        cash = state.cash
        equity = state.equity

        # --- risk exits ---
        if qty > 0 and cost > 0 and pos_value > 10_000_000:
            cur = (pos_value / cost - 1.0) * 10000.0
            if cur > self.peak_pos:
                self.peak_pos = cur
            if cur <= -CRASH_BPS:
                self.pause = CRASH_PAUSE_BARS
                self.ref = p
                self.peak_pos = 0.0
                self.riding = False
                order = self._sell_all_order(qty)
                return [order] if order is not None else []
            if (self.riding and self.peak_pos >= TRAIL_ARM_BPS
                    and cur <= self.peak_pos - TRAIL_DROP_BPS):
                self.peak_pos = 0.0
                self.riding = False
                self.ref = p
                order = self._sell_all_order(qty)
                return [order] if order is not None else []
            if bear and r30 < BEAR_TRIM_R30_BPS:
                self.riding = False
                self.ref = p
                order = self._sell_order(TRIM_NOTIONAL, p, qty)
                return [order] if order is not None else []
        else:
            self.peak_pos = 0.0

        # --- trend rider: build up to 95% weight while the trend is up ---
        w = pos_value / equity if equity > 0 else 0.0
        if (bull and r30 >= RIDER_R30_BPS and ema5 is not None
                and ema20 is not None and ema5 > ema20):
            self.riding = True
        if self.riding and w < MAX_WEIGHT:
            amt = min(TRANCHE, int((MAX_WEIGHT - w) * equity), cash)
            order = self._buy_order(amt)
            if order is not None:
                self.ref = p
                return [order]
        if self.riding and not bull:
            self.riding = False

        # --- grid: buy the dip, sell the rally, in $150 steps ---
        if p <= self.ref * (1 - GRID_STEP_BPS / 10000.0):
            if bear and r30 < BEAR_BLOCK_BPS:
                return []
            amt = min(TRANCHE, equity - pos_value, cash)
            order = self._buy_order(amt)
            if order is not None:
                self.ref = p
                return [order]
            return []
        if p >= self.ref * (1 + GRID_STEP_BPS / 10000.0):
            if qty > 0:
                order = self._sell_order(TRANCHE, p, qty)
                if order is not None:
                    self.ref = p
                    return [order]
            return []
        return []


def main():
    bot = TrendGridBot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
