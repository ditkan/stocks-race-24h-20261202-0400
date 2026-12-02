"""Tokenized-stock trend rider for make.fun: stocks-race-24h-20261202-0400.

Trades four tokenized US stocks/ETFs (NVDAX, QQQX, SPYX, TSLAX) on 1-minute
on-chain bars, long only, starting from $1,000 paper USDC.

Strategy (every decision is causal: only bars received so far are used):
- Per asset, watch the trailing 60-bar close return. Enter long with 10% of
  equity when it clears an entry threshold (NVDAX/TSLAX 50 bps, QQQX 30 bps,
  SPYX 25 bps -- the smaller thresholds match those assets' smaller typical
  hourly moves) and only during active hours, 08:00-18:00 UTC, when the
  underlying US session moves the pools; overnight the pools mostly drift.
- Scale in: up to 5 tranches of 10% of equity, one more each time the price has
  risen a further 30 bps and the 60-bar return still clears the threshold
  (at most 50% of equity in one asset, the harness cap).
- Scale out: sell half the position at +200 bps from the first entry, then
  half of the rest at +250 bps, so a winning trend banks profit in pieces.
- Exit the rest on a wide trailing stop (250 bps below the peak since entry),
  a 400 bps stop-loss from the first entry, or the 60-bar return falling to
  -50 bps or worse.
- After a full exit, wait 60 bars before re-entering the same asset, so a
  choppy asset cannot churn the book.
- No orders during warm-up, and never more than one order per asset per batch.

Costs: a full-size round trip pays about 42 bps in fee, slippage and impact,
so entries need a real multi-hour move behind them; the thresholds above are
set so a trade only fires on one.

Deterministic: no clock (the hour comes from the batch time), no network, no
randomness, no files; all thresholds are integer basis points and every order
is derived from the bars and the account the harness sent.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

BPS = 10_000
SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")
# Entry threshold on the trailing 60-bar return, in bps, per asset.
ENTRY_BPS = {"NVDAX": 50, "TSLAX": 50, "QQQX": 30, "SPYX": 25}
WINDOW = 60                    # bars of the trailing return
ADD_STEP_BPS = 30              # price must rise this far for another tranche
MAX_TRANCHES = 5               # tranches of 10% of equity each
TRANCHE_NUM = 1
TRANCHE_DEN = 10
TP1_BPS = 200                  # first take-profit, sell half
TP2_BPS = 250                  # second take-profit, sell half of the rest
TRAIL_BPS = 250                # trailing stop below the peak since entry
STOP_BPS = 400                 # stop-loss below the first entry
EXIT_BPS = -50                 # momentum-reversal exit on the 60-bar return
COOLDOWN_BARS = 60             # bars to wait after a full exit
MIN_HOLD_BARS = 5              # bars before any exit may fire
ACTIVE_HOURS = (8, 18)         # UTC hours in which a new entry may open
MAX_SLIPPAGE_BPS = 300         # bound on the move from the latest close
MIN_NOTIONAL = 1_000_000       # 1 USDC, in micro-USDC


def _new_position_state():
    return {
        "closes": [],       # closes received so far, oldest first
        "tr": 0,            # tranches bought in the current position
        "entry": 0,         # close at the first entry
        "peak": 0,          # highest close since the first entry
        "last_add": 0,      # close at the latest scale-in
        "held": 0,          # bars the current position has been held
        "cool": 0,          # bars left before this asset may re-enter
        "tp1": False,       # first take-profit taken
        "tp2": False,       # second take-profit taken
    }


class Rider:
    """Per-asset state and the decision function, kept apart from the wire."""

    def __init__(self):
        self.pos = {s: _new_position_state() for s in SYMBOLS}

    def _ret60_bps(self, closes):
        """Trailing 60-bar return in bps, or None before 61 closes."""
        if len(closes) < WINDOW + 1:
            return None
        return closes[-1] * BPS // closes[-WINDOW - 1] - BPS

    def _reset(self, st, cool):
        st["tr"] = 0
        st["peak"] = 0
        st["held"] = 0
        st["tp1"] = False
        st["tp2"] = False
        if cool:
            st["cool"] = COOLDOWN_BARS

    def decide(self, state, batch):
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym in self.pos:
                self.pos[sym]["closes"].append(int(bar["c"]))

        if state.warming_up:
            return []

        hour = (batch["t"] // 3_600_000) % 24
        orders = []
        spent = 0  # buys of this reply, against the cash held when deciding

        for sym in SYMBOLS:
            if sym not in state.symbols:
                continue
            st = self.pos[sym]
            close = state.close(sym)
            if close is None:
                continue
            if st["cool"] > 0:
                st["cool"] -= 1
            holding = state.positions.get(sym) is not None and state.positions[sym].qty > 0
            ret = self._ret60_bps(st["closes"])

            if holding:
                st["held"] += 1
                if close > st["peak"]:
                    st["peak"] = close
                qty = state.positions[sym].qty
                # Take-profit 1: sell half at +200 bps from the first entry.
                if (not st["tp1"] and st["held"] >= MIN_HOLD_BARS
                        and close * BPS >= st["entry"] * (BPS + TP1_BPS)):
                    sell_q = qty // 2 if qty // 2 > 0 else qty
                    orders.append({"side": "sell", "symbol": sym, "qty": sell_q,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    st["tp1"] = True
                    if sell_q >= qty:
                        self._reset(st, cool=True)
                    continue
                # Take-profit 2: sell half of the rest at +250 bps.
                if (st["tp1"] and not st["tp2"] and st["held"] >= MIN_HOLD_BARS
                        and close * BPS >= st["entry"] * (BPS + TP2_BPS)):
                    sell_q = qty // 2 if qty // 2 > 0 else qty
                    orders.append({"side": "sell", "symbol": sym, "qty": sell_q,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    st["tp2"] = True
                    if sell_q >= qty:
                        self._reset(st, cool=True)
                    continue
                exit_now = False
                if st["held"] >= MIN_HOLD_BARS:
                    if close * BPS <= st["peak"] * (BPS - TRAIL_BPS):
                        exit_now = True
                    if close * BPS <= st["entry"] * (BPS - STOP_BPS):
                        exit_now = True
                    if ret is not None and ret <= EXIT_BPS:
                        exit_now = True
                if exit_now:
                    orders.append({"side": "sell", "symbol": sym, "qty": qty,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    self._reset(st, cool=True)
                elif (st["tr"] < MAX_TRANCHES and st["cool"] == 0
                        and ret is not None and ret >= ENTRY_BPS[sym]
                        and close * BPS >= st["last_add"] * (BPS + ADD_STEP_BPS)):
                    amt = state.equity * TRANCHE_NUM // TRANCHE_DEN
                    amt = min(amt, state.weight_room(sym))
                    if amt >= MIN_NOTIONAL and spent + amt <= state.cash:
                        orders.append({"side": "buy", "symbol": sym,
                                       "notional_quote_units": amt,
                                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
                        spent += amt
                        st["tr"] += 1
                        st["last_add"] = close
            else:
                if st["tr"] != 0:
                    self._reset(st, cool=False)
                if st["cool"] > 0 or len(st["closes"]) < WINDOW + 2:
                    continue
                if not (ACTIVE_HOURS[0] <= hour < ACTIVE_HOURS[1]):
                    continue
                if ret is not None and ret >= ENTRY_BPS[sym]:
                    amt = state.equity * TRANCHE_NUM // TRANCHE_DEN
                    amt = min(amt, state.weight_room(sym))
                    if amt >= MIN_NOTIONAL and spent + amt <= state.cash:
                        orders.append({"side": "buy", "symbol": sym,
                                       "notional_quote_units": amt,
                                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
                        spent += amt
                        st["tr"] = 1
                        st["entry"] = close
                        st["peak"] = close
                        st["last_add"] = close
                        st["held"] = 0
                        st["tp1"] = False
                        st["tp2"] = False
        return orders


def main():
    rider = Rider()
    makefun_bars.run(rider.decide)


if __name__ == "__main__":
    main()
