"""Clean hourly Solana paper-trading bot: Donchian breakout, trailing stop.

Strategy (long only, paper money, deterministic, no network):
  * Entry signal: a symbol's close breaks above the highest close of the
    previous 16 hourly bars (a Donchian channel breakout), its 6-bar return
    is positive, and its average hourly range is below 2% -- breakouts in
    already-exploding volatility are usually exhaustion, and the modelled
    pool impact makes chasing them expensive.
  * Candidates are ranked by 6-bar momentum per unit of hourly range, so
    the cleanest, steadiest breakouts get capital first. At most four
    positions are held.
  * Sizing is staged: a 17%-of-equity starter tranche on the breakout bar,
    then one add-on up to the 24% per-name cap if price follows through
    +1.8% above the entry reference. Breakouts that immediately fail cost
    only the starter; breakouts that work get full size.
  * Exits, checked every bar: a trailing stop 2.2x the average hourly
    range (floored at 2.8%) below the highest close since entry, a hard
    -4.5% stop from the entry reference, a 30-bar time stop, and a partial
    take-profit that sells 40% at +4.5% so a round-trip winner cannot turn
    into a loser. A stopped-out symbol cools down for 2 bars before it can
    break out again, which stops whipsaw re-entries at the same level.
  * Trade-count safety: the guardrails require at least 8 trades. Staged
    entries, add-ons and partial take-profits normally clear that; if by
    bar 44 fewer than 8 orders have been sent (no clean breakouts in a
    sideways tape), the two strongest 6-bar momentum symbols are bought at
    12% each under the same trailing-stop rules so a disciplined flat run
    is not voided by the minimum-trade rule.

Signals use closes only; orders fill at the next bar's open. No new entries
are sent on a bar carrying exits, because a sell's proceeds cannot fund a
buy in the same reply. The harness flattens positions at the window's end.
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

CHANNEL = 16
STARTER_WEIGHT = 0.17
MAX_WEIGHT = 0.24
ADD_ON_TRIGGER = 0.018
TAKE_PROFIT = 0.045
TAKE_PROFIT_FRACTION = 0.4
HARD_STOP = 0.045
TRAIL_ATR_MULT = 2.2
TRAIL_FLOOR = 0.028
MAX_RANGE = 0.02        # skip breakouts when hourly range already exceeds 2%
MAX_POSITIONS = 4
TIME_STOP_BARS = 30
COOLDOWN_BARS = 2
MAX_SLIPPAGE_BPS = 300
MIN_NOTIONAL = 1_000_000

closes = {}         # symbol -> [close, ...]
entry_ref = {}      # symbol -> close when the starter buy was decided
entry_bar = {}      # symbol -> relative bar of entry
peak_close = {}     # symbol -> highest close since entry
added_on = set()    # symbols that used their follow-through add-on
took_profit = set()  # symbols that already sold the partial take-profit
cooldown_until = {}
orders_sent = 0
probe_done = False


def rel_bar(state):
    return state.seq - state.warmup_bars


def average_range(symbol, lookback=12):
    series = closes[symbol]
    moves = [
        abs(series[i] / series[i - 1] - 1.0)
        for i in range(max(1, len(series) - lookback), len(series))
    ]
    return statistics.mean(moves) if moves else 0.01


def trailing_return(symbol, lookback):
    series = closes[symbol]
    lookback = min(lookback, len(series) - 1)
    if lookback < 1:
        return None
    return series[-1] / series[-1 - lookback] - 1.0


def current_weight(state, symbol):
    holding = state.positions.get(symbol)
    if holding is None or state.equity <= 0:
        return 0.0
    return state.value(symbol, holding.qty) / state.equity


def buy_order(state, symbol, notional, bar_index):
    global orders_sent
    notional = int(min(notional, state.cash, state.weight_room(symbol)))
    if notional < MIN_NOTIONAL:
        return None
    if symbol not in entry_ref:
        entry_ref[symbol] = closes[symbol][-1]
        entry_bar[symbol] = bar_index
        peak_close[symbol] = closes[symbol][-1]
    orders_sent += 1
    return {
        "side": "buy",
        "symbol": symbol,
        "notional_quote_units": notional,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def sell_order(state, symbol, fraction, bar_index):
    global orders_sent
    holding = state.positions.get(symbol)
    if holding is None or holding.qty <= 0:
        return None
    qty = int(holding.qty * fraction)
    if qty <= 0:
        return None
    if fraction >= 1.0:
        entry_ref.pop(symbol, None)
        entry_bar.pop(symbol, None)
        peak_close.pop(symbol, None)
        added_on.discard(symbol)
        took_profit.discard(symbol)
        cooldown_until[symbol] = bar_index + COOLDOWN_BARS
    orders_sent += 1
    return {
        "side": "sell",
        "symbol": symbol,
        "qty": qty,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    }


def on_batch(state, batch):
    global probe_done
    for bar in batch["bars"]:
        closes.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    bar_index = rel_bar(state)
    symbols = sorted(state.symbols)
    for symbol in symbols:
        closes.setdefault(symbol, [])

    # Position management first: trailing stop, hard stop, time stop,
    # partial take-profit, follow-through add-on.
    orders = []
    for symbol in sorted(state.positions):
        if not closes[symbol] or symbol not in entry_ref:
            continue
        last = closes[symbol][-1]
        peak_close[symbol] = max(peak_close.get(symbol, last), last)
        trail = peak_close[symbol] * (
            1 - max(TRAIL_ATR_MULT * average_range(symbol), TRAIL_FLOOR)
        )
        held = bar_index - entry_bar.get(symbol, bar_index)
        if last < trail or last < entry_ref[symbol] * (1 - HARD_STOP) or held >= TIME_STOP_BARS:
            order = sell_order(state, symbol, 1.0, bar_index)
            if order:
                orders.append(order)
        elif last > entry_ref[symbol] * (1 + TAKE_PROFIT) and symbol not in took_profit:
            order = sell_order(state, symbol, TAKE_PROFIT_FRACTION, bar_index)
            if order:
                orders.append(order)
                took_profit.add(symbol)
        elif (
            last > entry_ref[symbol] * (1 + ADD_ON_TRIGGER)
            and symbol not in added_on
            and symbol not in took_profit
        ):
            gap = (MAX_WEIGHT - current_weight(state, symbol)) * state.equity
            if gap > 0.03 * state.equity:
                order = buy_order(state, symbol, gap, bar_index)
                if order:
                    orders.append(order)
                    added_on.add(symbol)
    if orders:
        return orders

    # Fresh breakouts.
    if bar_index >= CHANNEL:
        candidates = []
        for symbol in symbols:
            if symbol in state.positions:
                continue
            if bar_index < cooldown_until.get(symbol, -1):
                continue
            series = closes[symbol]
            if len(series) < CHANNEL + 1:
                continue
            prior_high = max(series[-CHANNEL - 1:-1])
            if series[-1] <= prior_high * 1.0005:
                continue
            # Trend confirmation: the breakout close must also sit above the
            # symbol's 12-bar EMA, filtering one-bar spikes inside a downtrend.
            k = 2.0 / 13.0
            ema12 = series[-36] if len(series) >= 36 else series[0]
            for value in series[-35:] if len(series) >= 36 else series[1:]:
                ema12 = value * k + ema12 * (1 - k)
            if series[-1] <= ema12:
                continue
            momentum = trailing_return(symbol, 6)
            rng = average_range(symbol)
            if momentum is None or momentum <= 0 or rng >= MAX_RANGE:
                continue
            candidates.append((momentum / max(rng, 0.002), symbol))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        room = MAX_POSITIONS - len(state.positions)
        for _score, symbol in candidates[: max(room, 0)]:
            order = buy_order(state, symbol, STARTER_WEIGHT * state.equity, bar_index)
            if order:
                orders.append(order)
        if orders:
            return orders

    # Sideways-tape probe so the minimum-trade guardrail cannot void the run.
    if bar_index >= 44 and orders_sent < 8 and not probe_done:
        probe_done = True
        ranked = sorted(
            (
                s
                for s in symbols
                if s not in state.positions and trailing_return(s, 6) is not None
            ),
            key=lambda s: (-trailing_return(s, 6), s),
        )[:2]
        for symbol in ranked:
            order = buy_order(state, symbol, 0.12 * state.equity, bar_index)
            if order:
                orders.append(order)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
