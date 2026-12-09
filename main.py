# BTC Ledger bot v2: concentrated relative-strength trend following with rotation.
# (See STRATEGY.md for the evidence behind these parameters.)
#
# What changed from v1: when a different asset shows a stronger warm-step return,
# the bot rotates out of the current target into it (one round trip), and the exit
# stop widened slightly to -2.5%. Everything else is v1's structure: 20% step buys
# up to an 80% cap, exact-integer comparisons, a token trade in trendless windows.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line in, one decision line
# out, flushed before the next line is read. Every asset the harness names is
# tracked; all arithmetic is exact Python integers — no float, no clock, no
# randomness — so every replay is byte-identical.

import json
import sys

# --- strategy parameters, in steps (one step = one harness line per asset) ---
WARMUP = 16           # candles per asset before the first entry scan
ENTRY_NUM, ENTRY_DEN = 1, 200   # enter when warm-step return > 1/200 (= +0.5%)
EXIT_NUM, EXIT_DEN = 1, 40      # exit whole position when return < -1/40 (= -2.5%)
CAP_PCT = 80          # max share of equity committed to the one target asset
COOLDOWN = 24         # steps to wait after an exit before scanning again
RESCAN_EVERY = 4      # scan for a (new) target every this many steps
CONFIRM = 48          # the target must also be above its close CONFIRM steps ago
FALLBACK_AT = 48      # step after which a trendless window gets one token trade
BUY_PCT = 20          # each buy takes 20% of total holdings (the protocol minimum)
SELL_PCT = 100        # an exit or rotation sells the whole position

HOLD = '{"action":"hold"}'


def buy_line():
    return '{"action":"buy","pct":%d}' % BUY_PCT


def sell_line():
    return '{"action":"sell","pct":%d}' % SELL_PCT


def parse_candle(line):
    """One harness line as (asset, close); anything malformed becomes None (answered hold)."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(c, dict):
        return None
    asset, close = c.get("asset"), c.get("close")
    if not isinstance(asset, str) or not (1 <= len(asset) <= 20):
        return None
    if not isinstance(close, str) or not close.isascii() or not close.isdigit():
        return None
    return asset, int(close)


class TrendFollower:
    """The bot's whole state: per-asset close history plus the position plan."""

    def __init__(self):
        self.step = 0
        self.last_asset = None
        self.closes = {}            # asset -> [close, ...] in line order
        self.allocated = {}         # asset -> pct of equity its buy stack intends
        self.target = None          # asset currently being accumulated
        self.entry_px = 0           # target's close when the target was chosen
        self.cooldown_until = 0     # step before which no new target is taken
        self.fallback_done = False
        self.token = None           # asset mid-cycle on the one-off token trade
        self.token_selling = False

    def _alloc(self, asset):
        return self.allocated.get(asset, 0)

    def answer(self, asset, close):
        """One decision line for one candle line, in lockstep with the harness."""
        self.closes.setdefault(asset, []).append(close)

        # An exit fires on the target's own line, against its entry price.
        target = self.target
        if target is not None and asset == target and self._alloc(target) > 0:
            entry = self.entry_px
            if (close - entry) * EXIT_DEN < -EXIT_NUM * entry:
                self.allocated[target] = 0
                self.target = None
                self.cooldown_until = self.step + COOLDOWN
                return sell_line()

        # Finish the token trade: sell on the token asset's next line.
        if self.token is not None and asset == self.token and self.token_selling:
            self.token = None
            self.token_selling = False
            return sell_line()

        # A trendless window still gets exactly one filled trade: buy this asset's
        # line now, sell it on that asset's next line — buy and sell always the same asset.
        if (not self.fallback_done) and self.token is None and self.target is None \
                and self.step >= FALLBACK_AT:
            self.fallback_done = True
            self.token = asset
            self.token_selling = True
            return buy_line()

        # Scan: the strongest warm-step return above the threshold becomes the target;
        # a different, stronger asset rotates the position out of the old target.
        # The target must also sit above its close CONFIRM steps ago — a longer-horizon
        # confirmation that keeps bounce-fakes in falling markets out of the book.
        if self.step >= WARMUP and self.step > self.cooldown_until \
                and self.step % RESCAN_EVERY == 0:
            best, best_gain = None, None
            for a, cs in self.closes.items():
                if len(cs) > WARMUP:
                    base, cur = cs[-1 - WARMUP], cs[-1]
                    gain = (cur - base) * ENTRY_DEN - ENTRY_NUM * base
                    if gain > 0 and (best_gain is None or gain > best_gain):
                        best, best_gain = a, gain
            if best is not None and len(self.closes[best]) > CONFIRM:
                if self.closes[best][-1] <= self.closes[best][-1 - CONFIRM]:
                    best = None
            if best is not None and best != self.target:
                if self.target is not None and self._alloc(self.target) > 0:
                    self.allocated[self.target] = 0
                self.target = best
                self.entry_px = self.closes[best][-1]

        # Accumulate the target in 20% steps up to the cap.
        target = self.target
        if target is not None and asset == target and self._alloc(target) < CAP_PCT:
            self.allocated[target] = self._alloc(target) + BUY_PCT
            return buy_line()
        return HOLD


def main():
    bot = TrendFollower()
    write, flush = sys.stdout.write, sys.stdout.flush
    order = {}
    for line in sys.stdin:
        parsed = parse_candle(line)
        if parsed is None:
            write(HOLD)
            write("\n")
            flush()
            continue
        asset, close = parsed
        # Step counting: the harness sends one line per asset per step in a fixed
        # order, so a repeat of an asset, or moving to an asset seen earlier in the
        # same pass, marks the next step. Unknown asset names keep the count moving.
        if bot.last_asset is not None:
            prev = order.get(bot.last_asset, 0)
            cur = order.get(asset, 1 << 30)
            if asset == bot.last_asset or cur < prev:
                bot.step += 1
        order[asset] = order.get(asset, len(order))
        bot.last_asset = asset
        write(bot.answer(asset, close))
        write("\n")
        flush()


if __name__ == "__main__":
    main()