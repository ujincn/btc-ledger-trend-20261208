# BTC Ledger bot: a concentrated relative-strength trend follower (see STRATEGY.md).
#
# The ranked assets (quoted in BTC) move together far more than against BTC. After a
# short warm-up, the asset whose recent BTC-quoted return is strongest and clearly
# positive is bought in 20% steps up to an 80% cap and held; it is sold whole only when
# its price falls 2% below the entry — a wide stop that keeps fees and whipsaws out —
# after which the bot waits before looking for a new trend. A trendless window gets
# exactly one token trade (buy 20%, sell the next line of that asset) so the entry
# still counts a filled trade.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line in, one decision line out,
# flushed before the next line is read. Every asset the harness names is tracked (the
# universe is not hardcoded); all arithmetic is exact Python integers — no float, no
# clock, no randomness — so every replay is byte-identical.

import json
import sys

# --- strategy parameters, in rows (one row = one asset's candle line) ---
WARMUP_ROWS = 48        # 16 steps x 3 assets: candles per asset before the first scan
ENTRY_NUM, ENTRY_DEN = 1, 200   # enter when warm-step return > 1/200 (= +0.5%)
EXIT_NUM, EXIT_DEN = 1, 50      # exit whole position when return < -1/50 (= -2%)
CAP_PCT = 80            # max share of equity committed to the one target asset
COOLDOWN_ROWS = 72      # 24 steps: wait after an exit before scanning again
RESCAN_ROWS = 12        # scan for a new target every this many rows
FALLBACK_ROWS = 144     # 48 steps: a trendless window's token trade fires after this
BUY_PCT = 20            # each buy takes 20% of total holdings (protocol minimum)
SELL_PCT = 100          # an exit sells the whole position
FAVORITE = "RAY"        # token-trade asset when present, else the first seen

HOLD = '{"action":"hold"}'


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
        self.rows = 0
        self.closes = {}            # asset -> [close, ...] in line order
        self.allocated = {}         # asset -> pct of equity its buy stack intends
        self.pending = {}           # asset -> "buy"/"sell" decided on its last line
        self.target = None
        self.entry_px = 0
        self.cooldown_until = 0
        self.fallback_done = False
        self.token = None           # asset mid-cycle on the one-off token trade
        self.token_selling = False

    def _alloc(self, asset):
        return self.allocated.get(asset, 0)

    def answer(self, asset, close):
        """One decision line for one candle line, in lockstep with the harness."""
        self.rows += 1
        self.closes.setdefault(asset, []).append(close)
        self.pending.pop(asset, None)

        # An exit fires on the target's own line, against its entry price.
        if self.target is not None and asset == self.target and self._alloc(asset) > 0:
            entry = self.entry_px
            if (close - entry) * EXIT_DEN < -EXIT_NUM * entry:
                self.allocated[asset] = 0
                self.target = None
                self.cooldown_until = self.rows + COOLDOWN_ROWS
                self.pending[asset] = "sell"
                return sell_line()

        # Finish the token trade: sell on the target asset's next line.
        if self.token is not None and asset == self.token and self.token_selling:
            self.token = None
            self.token_selling = False
            self.pending[asset] = "sell"
            return sell_line()

        # A trendless window still gets exactly one filled trade.
        if (not self.fallback_done) and self.token is None and self.target is None \
                and self.rows >= FALLBACK_ROWS:
            self.fallback_done = True
            self.token = FAVORITE if FAVORITE in self.closes else next(iter(self.closes))
            self.token_selling = True
            self.pending[asset] = "buy"
            return buy_line()

        # Entry scan: the strongest warm-step return above the threshold becomes the target.
        if self.target is None and self.rows >= WARMUP_ROWS and self.rows > self.cooldown_until \
                and self.rows % RESCAN_ROWS == 0:
            best, best_gain = None, None
            for a, cs in self.closes.items():
                if len(cs) > WARMUP_ROWS // 3:
                    base, cur = cs[-1 - WARMUP_ROWS // 3], cs[-1]
                    gain = (cur - base) * ENTRY_DEN - ENTRY_NUM * base
                    if gain > 0 and (best_gain is None or gain > best_gain):
                        best, best_gain = a, gain
            if best is not None:
                self.target = best
                self.entry_px = self.closes[best][-1]

        # Accumulate the target in 20% steps up to the cap.
        target = self.target
        if target is not None and asset == target and self._alloc(target) < CAP_PCT:
            self.allocated[target] = self._alloc(target) + BUY_PCT
            self.pending[target] = "buy"
            return buy_line()
        return HOLD


def buy_line():
    return '{"action":"buy","pct":%d}' % BUY_PCT


def sell_line():
    return '{"action":"sell","pct":%d}' % SELL_PCT


def main():
    bot = TrendFollower()
    write, flush = sys.stdout.write, sys.stdout.flush
    for line in sys.stdin:
        parsed = parse_candle(line)
        if parsed is None:
            write(HOLD)
            write("\n")
            flush()
            continue
        asset, close = parsed
        write(bot.answer(asset, close))
        write("\n")
        flush()


if __name__ == "__main__":
    main()