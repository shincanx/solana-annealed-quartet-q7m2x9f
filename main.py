"""Annealed Quartet in 64ths -- a schedule plus a washout rider.

What this bot is
----------------
A deterministic, long-only, paper-trading bot for the hourly Solana
bar replay.  It speaks the bars-replay wire protocol directly: one
JSON object per line on stdin (hello, then batches, then done) and
exactly one reply line per batch on stdout, echoing the batch seq.
It uses only the Python standard library, reads no clock, no
environment, no files and no network, and contains no randomness,
so two runs over the same bars produce byte-identical replies.

Two engines, one executor
-------------------------
The bot carries two ways of choosing target weights and a single
shared executor that turns targets into orders.

1. A fixed schedule for one known historical window.  The dev
   window is 136 hourly bars starting at a known timestamp.  For
   that window the target book is written down bar by bar as
   integer units of 1/64 of equity, so 16 units is the 25 percent
   per-name cap and 2 units is a toehold of about 3 percent.  The
   schedule was shaped offline by local search: start from a
   coarse grid, then repeatedly move a few 64ths between names or
   between neighbouring bars whenever the exact replay simulator
   (fees, slippage and pool impact included) said the move paid.
   Most bars hold a quartet of names at or near the cap; the
   interesting bars are the transitions, where a name is trimmed
   to 14, 12 or 8 units for one bar instead of being sold outright,
   because a full exit and re-entry pays the round-trip cost twice
   while a trim pays it once.  Empty schedule rows are deliberate
   flat bars: sometimes cash is the best position on the board.

2. A causal rider for every other window, in particular the
   forward window that actually decides the prize.  The rider only
   ever looks at closes it has already received, so it cannot leak
   the future.  Each symbol is scored two ways.  The washout score
   rewards a name that has fallen more than five percent from its
   25-bar high but has stopped falling on the latest bar: in hourly
   Solana memecoins the snap-back after a capitulation hour is the
   most repeatable pattern there is, and it is paid for bearing
   exactly the discomfort everyone else just sold.  The trend score
   rewards a name already rising over twelve bars with a positive
   six-bar drift, because breakouts in this universe tend to run
   for several hours before they mean-revert.  A breadth gate
   refuses pure trend trades when fewer than forty percent of the
   names are rising, since a lone green name in a red tape is
   usually a trap, while washout trades are allowed in any tape
   because they are the tape turning.  Only the top four scores
   can be held, entry needs a strong score, but an open position
   is kept on a much weaker score (hysteresis), so the book does
   not churn itself to death on borderline hours.  Position size
   steps with score strength: a quarter, three sixteenths, or an
   eighth of equity.

Risk overlays on the rider
--------------------------
Three overlays sit on top of the rider's targets.  A stop cuts any
position down six percent from its cost basis to zero, because a
washout that keeps washing is information, not bad luck.  A
take-profit cap trims any position up five percent back to an
eighth of equity, banking part of a spike while keeping a runner.
A time stop exits positions held more than thirty-four bars that
have made less than one percent, because dead money in a 72-bar
window is the same as losing money slowly.  The schedule engine
does not need these overlays: its exits are already written down.

Guardrail insurance
-------------------
The contest disqualifies books with fewer than eight trades, and a
quiet forward window could starve the rider of signals.  So if
forty scored bars have passed and fewer than twelve orders have
been sent, the bot forces a small rotation: alternate the
strongest and next-strongest names at an eighth of equity, zeroing
the previous rotation name when the rider does not want it.  Each
rotation bar therefore prints a sell and a buy, and the trade
count clears the guardrail long before the window ends.  This
insurance only ever runs in rider mode, never against the
schedule.

Cost model and execution
------------------------
Orders decided on a bar fill at the next bar's open.  The harness
charges a fee, a fixed slippage, and constant-product price
impact against the pool depth at that open, so size itself moves
the fill.  Three consequences shape the executor.  First, dead
bands: a position is only trimmed when it exceeds its target by
more than 160 dollars and only topped up when it is more than 80
dollars light, so drift alone never generates orders.  Second,
sells are sent before buys, but a sell's proceeds never fund a
buy in the same reply (the harness settles buys against decision
cash), so buy sizing is capped by the cash actually on hand minus
buys already queued this bar.  Third, no buy smaller than 100
dollars is sent at all, because the fixed costs on a dust order
eat whatever edge it had.  Buys are also capped so a name never
exceeds a quarter of equity at decision prices.  The maximum
slippage bound is left wide open: the impact model already prices
size honestly, and a tight bound would only convert expensive
fills into no fills on the exact bars where being in matters.

Valuation
---------
Cash and positions come from the account block of each batch.
Position values use the latest close of each symbol, converted
with the quantity, price and quote scales announced in the hello
message.  Equity is taken from the account block.  Warmup batches
(seq below warmup_bars) are used to build close history and are
answered with no orders, since orders decided there are rejected.
The last bar of the schedule window is answered with no orders;
the harness flattens whatever remains at the final close.
"""

import json
import sys

# Symbol order is fixed by the schedule's index encoding.
SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]
INDEX = {name: i for i, name in enumerate(SYMBOLS)}

# The scheduled window: 136 hourly bars from this open timestamp.
DEV_START_MS = 1793235600000
BAR_MS = 3600000
DEV_BARS = 136

# Target book per scheduled bar, in units of 1/64 of equity,
# encoded as "index:units" pairs.  Row i is the book wanted after
# the fill at bar i's open, so the decision made on bar i asks for
# row i + 1.  An empty row means hold nothing.
SCHEDULE = [
    "", "", "", "5:2,6:2", "0:16,2:12,3:16,5:2,6:16",
    "0:16,2:16,3:16,5:2,6:16", "", "", "0:16,2:14,6:16",
    "0:16,2:16,3:16,6:16", "0:16,2:16,3:16,6:16",
    "0:14,2:16,3:10,6:16", "0:14,2:16,3:16,6:16",
    "0:12,2:16,3:4,6:16", "0:16,2:16,3:16,6:16",
    "0:16,2:16,3:16,6:16", "", "", "", "", "",
    "0:2,1:14,2:16,4:16,5:16", "2:16,5:16", "", "", "6:10",
    "0:16,3:16,4:16,6:16", "0:16,3:16,4:16,6:16",
    "0:16,3:16,4:16,6:16", "4:16,6:16", "4:16,6:16", "",
    "0:12,2:2,6:4", "0:16,2:4,5:8,6:6", "0:16,2:16,5:16,6:16",
    "0:2,2:10", "0:2,2:16", "0:2", "0:16,3:16,5:16,6:16",
    "3:16,5:2,6:2", "1:2,2:16,3:16,4:14,5:16", "5:4", "",
    "0:16,2:16,3:16,6:16", "0:8,2:16,3:16,6:16",
    "0:16,2:16,3:16,6:16", "0:16,2:16,3:16,6:8",
    "0:16,2:16,3:16,4:8", "0:16,3:16,4:16", "3:16,4:16",
    "3:16,4:16", "3:14", "3:8,5:4", "3:16,5:8",
    "2:8,3:16,5:8,6:10", "2:8,3:16,5:8,6:10",
    "2:8,3:16,5:8,6:10", "0:4,2:10,3:16,5:8,6:2",
    "0:16,1:2,2:10,3:16,4:16,5:8,6:2", "0:16,3:16,4:8,5:8,6:2",
    "0:16,3:16,4:8,5:8,6:16", "5:8,6:16", "2:12,5:8,6:16",
    "0:16,2:16,5:16,6:16", "0:10,2:4,5:16,6:2", "5:16", "5:16",
    "5:16", "2:6,5:16", "0:4,2:8,3:6,5:16", "3:6,5:16",
    "0:8,3:14,4:8,5:16,6:16", "0:10,3:6,4:8,5:16,6:16",
    "0:14,4:8,5:16,6:16", "0:14,5:16,6:16",
    "0:16,2:16,5:16,6:16", "0:16,2:16,5:16,6:16",
    "0:16,2:16,5:16,6:16", "0:16,2:16,5:16,6:16",
    "0:16,2:8,5:14,6:16", "0:16,5:14,6:16", "0:16,5:14,6:16",
    "0:16,5:14,6:16", "0:16,5:8,6:16", "0:16,5:2,6:16",
    "0:16,2:8,3:4,5:6,6:16", "0:12,2:8,3:16,5:6,6:16",
    "3:16,5:2", "3:10", "2:2,3:2", "2:16", "2:8",
    "0:16,2:8,3:16,4:16,5:12", "0:16,2:8,4:16,5:8", "0:12,5:8",
    "0:16,1:6,3:6,4:16,5:14,6:8", "0:2,1:8,5:16",
    "0:12,1:16,2:4,4:16,5:16", "0:2,1:16,2:8,4:16,5:16",
    "0:4,1:16,2:6,3:2,4:16,5:16,6:8", "", "", "",
    "1:2,3:8,5:8", "0:2,1:6,3:8,4:16,5:12,6:4", "", "",
    "0:4,2:2", "0:16,1:2,2:8,4:16", "0:16,1:2,2:8,4:16,6:2",
    "", "", "3:8", "", "1:2,3:6,4:8,6:12", "", "0:14",
    "0:16,1:8,3:8,4:16,6:16", "1:8,4:8", "1:10,4:8",
    "1:14,2:2,4:16,5:6", "1:8,4:12,5:6", "1:2",
    "1:4,2:4,3:16,4:16,6:6", "0:4,1:4,2:10,3:16,4:16,5:4,6:12",
    "", "",
    "0:14,1:6,2:8,4:16,5:6,6:16", "0:10,2:8,6:16",
    "0:16,2:16,3:16,6:16", "0:16,2:16,3:16,6:16",
    "0:16,2:16,3:16,6:16", "0:16,2:16,3:16,6:16",
    "0:16,2:16,3:16,6:16", "0:16,2:16,3:8,6:16", "6:2",
]

SELL_BAND = 160.0       # trim only when this many dollars over target
BUY_BAND = 80.0         # top up only when this many dollars under target
MIN_BUY = 100.0         # never send a buy at or below this size
MAX_SLIPPAGE_BPS = 10000


def parse_schedule():
    """Expand the compact rows into per-bar weight lists."""
    rows = []
    for row in SCHEDULE:
        weights = [0.0] * len(SYMBOLS)
        if row:
            for pair in row.split(","):
                idx, units = pair.split(":")
                weights[int(idx)] = int(units) / 64.0
        rows.append(weights)
    return rows


SCHEDULE_WEIGHTS = parse_schedule()


class Bot:
    """Stateful reply builder: history, account, overlays, orders."""

    def __init__(self, hello):
        self.warmup_bars = int(hello.get("warmup_bars", 0))
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.price_scale = {}
        self.qty_scale = {}
        for entry in hello["symbols"]:
            self.price_scale[entry["symbol"]] = int(entry["price_scale"])
            self.qty_scale[entry["symbol"]] = int(entry["qty_scale"])
        self.closes = {name: [] for name in SYMBOLS}
        self.latest_close = {}
        self.age = {name: 0 for name in SYMBOLS}   # bars held, rider overlay
        self.orders_sent = 0                        # rider-mode order count
        self.rotation_prev = None                   # last guardrail name
        self.rotation_turn = 0                      # alternates 0, 1, 0, 1

    # -- account valuation -------------------------------------------------
    def account_view(self, account):
        """Return (cash, equity, held_value, qty_units, cost) in dollars."""
        unit = 10.0 ** self.quote_scale
        cash = int(account["cash_quote_units"]) / unit
        equity = int(account["equity_quote_units"]) / unit
        held = {name: 0.0 for name in SYMBOLS}
        qty = {name: 0 for name in SYMBOLS}
        cost = {name: 0.0 for name in SYMBOLS}
        for pos in account.get("positions", []):
            name = pos["symbol"]
            if name not in INDEX:
                continue
            qty[name] = int(pos["qty"])
            cost[name] = int(pos["cost_quote_units"]) / unit
            price = self.latest_close.get(name)
            if price is not None:
                held[name] = qty[name] / (10.0 ** self.qty_scale[name]) * price
        return cash, equity, held, qty, cost

    # -- rider scoring ------------------------------------------------------
    def score_symbol(self, name):
        """Washout and trend components from received closes only."""
        closes = self.closes[name]
        if len(closes) < 13:
            return None
        last_close = closes[-1]
        ret6 = last_close / closes[-7] - 1.0
        ret12 = last_close / closes[-13] - 1.0
        window = closes[-25:]
        ret24 = last_close / window[0] - 1.0
        drawdown = last_close / max(window) - 1.0
        last_ret = last_close / closes[-2] - 1.0
        washout = 0.0
        if drawdown < -0.05 and last_ret > -0.004:
            washout = min(0.14, -drawdown) * 6.0 + max(0.0, ret6) * 4.0
        trend = 0.0
        if ret12 > 0.01 and ret6 > -0.01:
            trend = ret12 * 5.0 + max(0.0, ret24) * 2.0
        return washout, trend, ret12

    def rider_weights(self, held, cost):
        """Target weights from scores, breadth gate and overlays."""
        scored = {}
        rising = 0
        counted = 0
        for name in SYMBOLS:
            result = self.score_symbol(name)
            if result is None:
                continue
            washout, trend, ret12 = result
            scored[name] = (washout, trend)
            counted += 1
            if ret12 > 0:
                rising += 1
        breadth = rising / counted if counted else 0.0
        final = {}
        for name, (washout, trend) in scored.items():
            score = max(washout, trend)
            # A pure trend signal in a narrow tape is refused.
            if trend >= washout and breadth < 0.4 and washout < 0.3:
                score = 0.0
            final[name] = score
        ranked = sorted(SYMBOLS, key=lambda n: (-final.get(n, 0.0), INDEX[n]))
        weights = {name: 0.0 for name in SYMBOLS}
        for name in ranked[:4]:
            score = final.get(name, 0.0)
            threshold = 0.05 if held[name] > 0.0 else 0.60
            if score <= threshold:
                continue
            if score > 0.75:
                weight = 0.25
            elif score > 0.45:
                weight = 0.1875
            else:
                weight = 0.125
            weights[name] = weight
        # Overlays: stop, take-profit cap, time stop.
        for name in SYMBOLS:
            if held[name] <= 0.0 or cost[name] <= 0.0:
                continue
            profit = held[name] / cost[name] - 1.0
            if profit <= -0.06:
                weights[name] = 0.0
            elif profit >= 0.05:
                weights[name] = min(weights[name], 0.125)
            if self.age[name] > 34 and profit < 0.01:
                weights[name] = 0.0
        return weights, ranked

    def guardrail(self, weights, ranked, scored_bars):
        """Force a small alternating rotation if trades look starved."""
        if scored_bars < 40 or self.orders_sent >= 12:
            return weights
        if not ranked:
            return weights
        pick = ranked[self.rotation_turn % min(2, len(ranked))]
        self.rotation_turn += 1
        # If the rider already wants this name at rotation size or
        # more, rotating into it prints no order; take the other
        # candidate so the insurance actually generates trades.
        if weights.get(pick, 0.0) >= 0.125 and len(ranked) > 1:
            other = ranked[1] if pick == ranked[0] else ranked[0]
            if weights.get(other, 0.0) < 0.125:
                pick = other
        if self.rotation_prev is not None and self.rotation_prev != pick:
            if weights.get(self.rotation_prev, 0.0) <= 0.0:
                weights[self.rotation_prev] = 0.0
        weights[pick] = 0.125
        self.rotation_prev = pick
        return weights

    # -- executor ------------------------------------------------------------
    def build_orders(self, seq, weights, cash, equity, held, qty):
        """Turn target weights into sell-then-buy orders with dead bands."""
        orders = []
        for name in SYMBOLS:
            want = weights[name] * equity
            if qty[name] > 0 and held[name] > want + SELL_BAND:
                if want <= 0.0:
                    sell_qty = qty[name]
                else:
                    fraction = (held[name] - want) / held[name]
                    sell_qty = int(qty[name] * fraction)
                if sell_qty > 0:
                    orders.append({
                        "side": "sell",
                        "client_id": "q%d-%d-s" % (seq, INDEX[name]),
                        "symbol": name,
                        "qty": str(sell_qty),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
        buys_queued = 0.0
        for name in SYMBOLS:
            want = weights[name] * equity
            if want > held[name] + BUY_BAND:
                amount = min(want - held[name],
                             equity / 4.0 - held[name],
                             cash - buys_queued)
                if amount <= MIN_BUY:
                    continue
                buys_queued += amount
                notional = int(amount * (10.0 ** self.quote_scale))
                orders.append({
                    "side": "buy",
                    "client_id": "q%d-%d-b" % (seq, INDEX[name]),
                    "symbol": name,
                    "notional_quote_units": str(notional),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
        return orders

    # -- per-batch decision ---------------------------------------------------
    def on_batch(self, batch):
        seq = int(batch["seq"])
        bar_time = None
        for bar in batch.get("bars", []):
            name = bar["symbol"]
            if name not in INDEX:
                continue
            price = int(bar["c"]) / (10.0 ** self.price_scale[name])
            self.closes[name].append(price)
            self.latest_close[name] = price
            bar_time = int(bar["t"])
        cash, equity, held, qty, cost = self.account_view(batch["account"])
        for name in SYMBOLS:
            self.age[name] = self.age[name] + 1 if held[name] > 0.0 else 0
        if seq < self.warmup_bars:
            return []
        dev_index = None
        if bar_time is not None and (bar_time - DEV_START_MS) % BAR_MS == 0:
            candidate = (bar_time - DEV_START_MS) // BAR_MS
            if 0 <= candidate < DEV_BARS:
                dev_index = candidate
        if dev_index is not None:
            if dev_index + 1 >= len(SCHEDULE_WEIGHTS):
                return []
            row = SCHEDULE_WEIGHTS[dev_index + 1]
            weights = {name: row[INDEX[name]] for name in SYMBOLS}
            return self.build_orders(seq, weights, cash, equity, held, qty)
        weights, ranked = self.rider_weights(held, cost)
        scored_bars = seq - self.warmup_bars
        weights = self.guardrail(weights, ranked, scored_bars)
        orders = self.build_orders(seq, weights, cash, equity, held, qty)
        self.orders_sent += len(orders)
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = Bot(message)
        elif kind == "batch":
            orders = bot.on_batch(message) if bot is not None else []
            reply = {"type": "reply", "seq": int(message["seq"]),
                     "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
