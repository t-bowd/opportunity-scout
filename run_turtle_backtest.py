"""
Portfolio backtest of the Turtle breakout rules, on instruments we could actually
trade in the Alpaca cash account.

    python run_turtle_backtest.py                 # the 5-asset portfolio
    python run_turtle_backtest.py --per-asset     # also per-asset breakdown
    python run_turtle_backtest.py --start 2016-01-01

WHY THIS EXISTS
The published result (27.3%/yr, PF 1.88, Sharpe 1.04, 2016-2026) comes from a
backtest nobody can see — the author's TradingView script is an indicator(), not
a strategy(), so it cannot produce those numbers and they cannot be checked. This
reproduces the rules independently. If the figures do not come out near his, the
rest of the evaluation is moot.

THE RULES (from the published Pine source)
  entry   price exceeds the highest high of the last 20 COMPLETED days
  stop    entry fill - 2 x ATR(20, Wilder), fixed for the life of the trade
  trail   lowest low of the last 10 completed days, recomputed daily
  exit    whichever of stop/trail is HIGHER, first touch, no take profit
  long only

WHERE THIS DELIBERATELY DIFFERS FROM HIS TEST, AND WHY
  * Whole shares only. Alpaca fractional orders are DAY time-in-force and cannot
    carry a resting stop, so fractional is unusable for this strategy. Position
    sizes therefore quantise, which bites hardest on high-priced tickers.
  * No leverage. His 2%-of-high-water-mark sizing on CFDs implies notional well
    above equity. Here a position is capped by cash on hand, so the sizing rule
    is a ceiling rather than a target.
  * Gap-honest fills. Entry fills at max(band, open) and exits at
    min(open, level) — a gap through the stop costs the gap, as it would live.
  * No swap/financing cost (a cash equity account pays none), and no commission
    (Alpaca US equities are free). This makes OUR version cheaper than his, and
    is why the day-trading variant he preferred is irrelevant here — it existed
    to dodge financing, and it needs an 18:00 NY re-entry that US equities cannot
    do anyway.

The benchmark is NOT zero. Equal-weight buy-and-hold of the same assets over the
same window returns ~21%/yr, because the test window is a bull market in all five.
Beating zero is not the bar; beating that is.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import urllib.request
from bisect import bisect_right
from datetime import date, datetime, timezone

# Long-history tickers for the SIMULATION. We would trade the cheaper share class
# of the same underlying (QQQM, GLDM, SPLG, IBIT) to keep whole-share quantisation
# tolerable at a four-figure account; those have too little history to test on.
ASSETS = {
    "SPY": "S&P 500",
    "QQQ": "Nasdaq 100",
    "GLD": "Gold",
    "SLV": "Silver",
    "BTC-USD": "Bitcoin",
}

ENTRY_LOOKBACK = 20      # highest high of the last N completed days
EXIT_LOOKBACK = 10       # lowest low of the last M completed days
ATR_LEN = 20
ATR_MULT = 2.0
RISK_FRAC = 0.02         # 2% of the high-water mark per trade
START_EQUITY = 100_000.0


# --- data ----------------------------------------------------------------------

def fetch(symbol: str, start: str) -> list[dict]:
    """Daily OHLC bars, oldest first. Rows with any missing field are dropped."""
    t0 = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?period1={t0}&period2=9999999999&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "OpportunityScout"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    out = []
    for ts, o, h, l, c in zip(res["timestamp"], q["open"], q["high"], q["low"], q["close"]):
        if None in (o, h, l, c):
            continue
        out.append({"d": datetime.fromtimestamp(ts, tz=timezone.utc).date(),
                    "o": float(o), "h": float(h), "l": float(l), "c": float(c)})
    out.sort(key=lambda b: b["d"])
    return out


def with_indicators(bars: list[dict]) -> list[dict]:
    """Attach the bands and ATR as of the PRIOR completed day.

    Every level a decision uses must be knowable before the bar opens, or the
    backtest quietly trades on tomorrow's information. So bar i carries the
    highest high / lowest low / ATR computed over bars strictly before i.
    """
    atr = None
    tr_seed: list[float] = []
    for i, b in enumerate(bars):
        prior = bars[max(0, i - ENTRY_LOOKBACK):i]
        b["entry_band"] = max(x["h"] for x in prior) if len(prior) == ENTRY_LOOKBACK else None
        prior_exit = bars[max(0, i - EXIT_LOOKBACK):i]
        b["exit_band"] = min(x["l"] for x in prior_exit) if len(prior_exit) == EXIT_LOOKBACK else None
        b["atr"] = atr

        # Advance the ATR with THIS bar, so it is available from bar i+1 onward.
        if i == 0:
            tr = b["h"] - b["l"]
        else:
            pc = bars[i - 1]["c"]
            tr = max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc))
        if atr is None:
            tr_seed.append(tr)
            if len(tr_seed) == ATR_LEN:
                atr = sum(tr_seed) / ATR_LEN
        else:
            atr = (atr * (ATR_LEN - 1) + tr) / ATR_LEN
    return bars


# --- the simulation -------------------------------------------------------------

class Position:
    __slots__ = ("symbol", "shares", "fill", "stop", "entry_date")

    def __init__(self, symbol, shares, fill, stop, entry_date):
        self.symbol, self.shares, self.fill = symbol, shares, fill
        self.stop, self.entry_date = stop, entry_date


def simulate(data: dict[str, list[dict]], whole_shares: bool = True,
             allow_leverage: bool = False) -> dict:
    """Run the portfolio. One shared cash balance, one position per asset at most."""
    dates = sorted({b["d"] for bars in data.values() for b in bars})
    index = {sym: {b["d"]: b for b in bars} for sym, bars in data.items()}

    cash = START_EQUITY
    high_water = START_EQUITY
    open_pos: dict[str, Position] = {}
    trades: list[dict] = []
    curve: list[tuple[date, float]] = []
    concurrent: list[int] = []

    for day in dates:
        # --- exits first: a position that stops out frees cash the same day, but
        # we do NOT let it fund an entry in the same bar, since we cannot know the
        # intraday order of the two fills.
        for sym in list(open_pos):
            bar = index[sym].get(day)
            if bar is None or bar["exit_band"] is None:
                continue
            pos = open_pos[sym]
            level = max(pos.stop, bar["exit_band"])
            if bar["l"] < level:
                fill = min(bar["o"], level)        # gap through costs the gap
                cash += pos.shares * fill
                pnl = (fill - pos.fill) * pos.shares
                trades.append({"symbol": sym, "entry": pos.entry_date, "exit": day,
                               "days": (day - pos.entry_date).days,
                               "in": pos.fill, "out": fill, "shares": pos.shares,
                               "pnl": pnl, "ret": fill / pos.fill - 1})
                del open_pos[sym]

        # --- entries
        for sym, bars in data.items():
            if sym in open_pos:
                continue
            bar = index[sym].get(day)
            if bar is None or bar["entry_band"] is None or bar["atr"] is None:
                continue
            if bar["h"] <= bar["entry_band"]:
                continue
            fill = max(bar["entry_band"], bar["o"])
            stop = fill - ATR_MULT * bar["atr"]
            risk_per_share = fill - stop
            if risk_per_share <= 0:
                continue

            budget = high_water * RISK_FRAC / risk_per_share
            if not allow_leverage:
                budget = min(budget, cash / fill)
            shares = math.floor(budget) if whole_shares else budget
            if shares <= 0:
                continue

            cash -= shares * fill
            pos = Position(sym, shares, fill, stop, day)

            # Same-bar stop: the published rules assume the stop was hit when both
            # fall inside one bar. Conservative, and it matters — a breakout day is
            # a wide-range day, so this is not a rare case.
            if bar["l"] < stop:
                cash += shares * stop
                trades.append({"symbol": sym, "entry": day, "exit": day, "days": 0,
                               "in": fill, "out": stop, "shares": shares,
                               "pnl": (stop - fill) * shares, "ret": stop / fill - 1})
            else:
                open_pos[sym] = pos

        # --- mark to market
        equity = cash
        for sym, pos in open_pos.items():
            bar = index[sym].get(day)
            px = bar["c"] if bar else pos.fill
            equity += pos.shares * px
        high_water = max(high_water, equity)
        curve.append((day, equity))
        concurrent.append(len(open_pos))

    return {"curve": curve, "trades": trades, "final": curve[-1][1] if curve else START_EQUITY,
            "concurrent": concurrent}


# --- statistics -----------------------------------------------------------------

def max_drawdown(curve: list[tuple[date, float]]) -> float:
    peak, worst = -1e18, 0.0
    for _, v in curve:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return worst * 100


def cagr(curve: list[tuple[date, float]]) -> float:
    if len(curve) < 2:
        return 0.0
    years = (curve[-1][0] - curve[0][0]).days / 365.25
    return ((curve[-1][1] / curve[0][1]) ** (1 / years) - 1) * 100 if years > 0 else 0.0


def sharpe(curve: list[tuple[date, float]]) -> float:
    rets = [curve[i][1] / curve[i - 1][1] - 1 for i in range(1, len(curve))
            if curve[i - 1][1] > 0]
    if len(rets) < 30:
        return 0.0
    sd = statistics.pstdev(rets)
    return (statistics.mean(rets) / sd) * math.sqrt(252) if sd else 0.0


def profit_factor(trades: list[dict]) -> float:
    wins = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    losses = -sum(t["pnl"] for t in trades if t["pnl"] < 0)
    return wins / losses if losses else float("inf")


def buy_hold_cagr(data: dict[str, list[dict]]) -> float:
    """Equal-weight, rebalance never — the honest benchmark for this window.

    The ARITHMETIC mean of the growth multiples is the right figure: split the
    money evenly on day one and never touch it, and the final value is the
    average of the multiples. Using a geometric mean here models rebalancing into
    the losers every day and badly understates a basket holding one huge winner
    — which is exactly the mistake that made this benchmark look like 21%/yr on a
    first pass instead of 33%/yr.
    """
    mults = []
    for bars in data.values():
        if len(bars) > 1:
            mults.append(bars[-1]["c"] / bars[0]["c"])
    if not mults:
        return 0.0
    first = min(b[0]["d"] for b in data.values())
    last = max(b[-1]["d"] for b in data.values())
    years = (last - first).days / 365.25
    growth = sum(mults) / len(mults)       # equal-weight, no rebalancing
    return (growth ** (1 / years) - 1) * 100


def report(label: str, res: dict, data: dict | None = None) -> None:
    curve, trades = res["curve"], res["trades"]
    wins = [t for t in trades if t["pnl"] > 0]
    print(f"\n{'─' * 72}\n{label}\n{'─' * 72}")
    if not curve:
        print("  no data")
        return
    print(f"  {curve[0][0]} -> {curve[-1][0]}   "
          f"${START_EQUITY:,.0f} -> ${res['final']:,.0f}")
    print(f"  CAGR {cagr(curve):+.1f}%   max drawdown {max_drawdown(curve):.1f}%   "
          f"profit factor {profit_factor(trades):.2f}   Sharpe {sharpe(curve):.2f}")
    print(f"  {len(trades)} trades, {len(wins) / len(trades) * 100:.0f}% winners"
          if trades else "  no trades")
    if res.get("concurrent"):
        c = res["concurrent"]
        print(f"  positions held: avg {statistics.mean(c):.1f}, max {max(c)}, "
              f"flat {sum(1 for x in c if x == 0) / len(c) * 100:.0f}% of days")
    if data:
        print(f"  equal-weight buy & hold over the same window: "
              f"{buy_hold_cagr(data):+.1f}% a year")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2016-01-01")
    ap.add_argument("--per-asset", action="store_true")
    ap.add_argument("--leverage", action="store_true",
                    help="ignore the cash cap, to isolate how much the cash "
                         "constraint (not the rules) costs us")
    args = ap.parse_args()

    print(f"Turtle breakout — {ENTRY_LOOKBACK}d entry / {EXIT_LOOKBACK}d trail / "
          f"{ATR_MULT}x ATR({ATR_LEN}) stop, long only, {RISK_FRAC:.0%} risk")
    data = {}
    for sym in ASSETS:
        bars = fetch(sym, args.start)
        if len(bars) < ENTRY_LOOKBACK + ATR_LEN:
            print(f"  {sym}: too little history, skipped")
            continue
        data[sym] = with_indicators(bars)
        print(f"  {sym:8} {len(bars):5} bars  {bars[0]['d']} -> {bars[-1]['d']}")

    report(f"PORTFOLIO — {len(data)} assets, whole shares, no leverage",
           simulate(data), data)

    if args.leverage:
        report("PORTFOLIO — sizing rule unconstrained by cash (not tradeable, "
               "shows what the cash cap costs)", simulate(data, allow_leverage=True))

    if args.per_asset:
        # Each asset against simply owning it. This is the comparison that decides
        # whether the rules add anything, and it is the one the published write-up
        # never makes.
        print(f"\n{'=' * 72}\nPER ASSET — the rules vs simply owning the thing\n{'=' * 72}")
        print(f"  {'asset':10} {'Turtle':>8} {'buy&hold':>9} {'diff':>8}   "
              f"{'TurtleDD':>9} {'trades':>7} {'win':>5}")
        for sym, bars in data.items():
            res = simulate({sym: bars})
            t_cagr = cagr(res["curve"])
            bh = (bars[-1]["c"] / bars[0]["c"]) ** (
                365.25 / (bars[-1]["d"] - bars[0]["d"]).days) - 1
            bh *= 100
            tr = res["trades"]
            win = sum(1 for t in tr if t["pnl"] > 0) / len(tr) * 100 if tr else 0
            print(f"  {sym:10} {t_cagr:+7.1f}% {bh:+8.1f}% {t_cagr - bh:+7.1f}%   "
                  f"{max_drawdown(res['curve']):+8.1f}% {len(tr):7} {win:4.0f}%")


if __name__ == "__main__":
    main()
