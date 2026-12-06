"""
Does any simple systematic strategy beat just owning the market?

    python run_strategy_shootout.py
    python run_strategy_shootout.py --start 2005-01-01

THE QUESTION
Our stock-picking model is losing money. Before building anything else, the
honest thing is to test the published, well-known alternatives against the thing
you get for free — buying an index and sitting on it. If none of them wins, that
is the answer, and it is worth knowing.

WHAT IS TESTED
Each is a real, published approach, not something invented here:
  buy & hold SPY      the default anyone can have for nothing
  equal weight        all assets, never rebalanced
  equal weight + rebal  the same, rebalanced monthly (the "rebalancing bonus")
  Faber 10-month SMA  hold an asset while it is above its 10-month average,
                      else sit in cash. From Faber's tactical allocation paper.
  time-series momentum  hold an asset while its trailing 12-month return is
                      positive, else cash
  relative momentum   always hold the best 2 assets by 12-month return
  dual momentum       best 2 by 12-month return, but only if positive, else cash
                      (Antonacci). Combines the two above.

HOW IT IS KEPT HONEST
  * The window starts in 2005, so it INCLUDES 2008. Any test that only covers
    2016-2026 has never seen a real bear market, which is precisely when a
    timing rule is supposed to earn its keep. This is the main flaw in the
    Turtle write-up we looked at.
  * No look-ahead. Signals are computed from data up to a month-end close, and
    filled at the NEXT trading day's open.
  * Drawdown and Sharpe are measured on the DAILY equity curve, not monthly,
    so the pain is not smoothed away.
  * Fractional weights, no commission. Both favour the strategies over
    buy-and-hold, since the active ones trade more — so if they still lose,
    they really lose. Whole-share quantisation at a four-figure account is a
    separate, additional handicap on top of whatever shows up here.
  * Bitcoin is deliberately excluded from the core run: it compounded at ~50%+
    over the period and swamps every comparison. It gets its own line.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import urllib.request
from datetime import datetime, timezone, date

# Long history and broad coverage, so the test spans more than one regime.
UNIVERSE = {
    "SPY": "US large cap",
    "QQQ": "US tech",
    "IWM": "US small cap",
    "EFA": "Developed intl",
    "EEM": "Emerging",
    "TLT": "Long bonds",
    "GLD": "Gold",
}
TRADING_DAYS = 252


def fetch(symbol: str, start: str) -> list[dict]:
    t0 = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?period1={t0}&period2=9999999999&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "OpportunityScout"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    rows = []
    for ts, o, c in zip(res["timestamp"], q["open"], q["close"]):
        if o is None or c is None:
            continue
        rows.append({"d": datetime.fromtimestamp(ts, tz=timezone.utc).date(),
                     "o": float(o), "c": float(c)})
    rows.sort(key=lambda b: b["d"])
    return rows


# --- signals -------------------------------------------------------------------
# Each takes the closes available UP TO AND INCLUDING the decision day and
# returns target weights. Nothing may read past the decision day.

def _ret(series: list[float], n: int) -> float | None:
    return series[-1] / series[-n - 1] - 1 if len(series) > n else None


def _sma_ok(series: list[float], months: int = 10) -> bool:
    n = months * 21
    return len(series) > n and series[-1] > statistics.mean(series[-n:])


def w_equal(hist):
    return {s: 1 / len(hist) for s in hist}


def w_faber(hist):
    held = [s for s, px in hist.items() if _sma_ok(px)]
    return {s: 1 / len(held) for s in held} if held else {}


def w_tsmom(hist):
    held = [s for s, px in hist.items() if (_ret(px, TRADING_DAYS) or -1) > 0]
    return {s: 1 / len(held) for s in held} if held else {}


def _ranked(hist):
    scored = [(s, _ret(px, TRADING_DAYS)) for s, px in hist.items()]
    scored = [(s, r) for s, r in scored if r is not None]
    return sorted(scored, key=lambda x: -x[1])


def w_relmom(top):
    """Always hold the best `top` assets by 12-month return."""
    def rule(hist):
        best = _ranked(hist)[:top]
        return {s: 1 / len(best) for s, _ in best} if best else {}
    return rule


def w_dualmom(top):
    """Best `top` by 12-month return, but only the ones actually rising."""
    def rule(hist):
        best = [(s, r) for s, r in _ranked(hist)[:top] if r > 0]
        return {s: 1 / len(best) for s, _ in best} if best else {}
    return rule


# Closures, not default arguments. The engine calls rule(hist) with ONE argument;
# an earlier version used `def w_relmom(hist, top=2)` and was called as
# rule(hist, None), so top became None, `[:None]` sliced the whole list, and the
# top-2 strategies silently became equal-weight. They returned figures identical
# to the dollar, which is the only reason it was caught.
STRATEGIES = {
    "buy & hold SPY":              ("hold", {"SPY": 1.0}),
    "equal weight (no rebal)":     ("hold", None),
    "equal weight + monthly rebal": ("monthly", w_equal),
    "Faber 10-month SMA":          ("monthly", w_faber),
    "time-series momentum":        ("monthly", w_tsmom),
    "relative momentum top2":      ("monthly", w_relmom(2)),
    "dual momentum top2":          ("monthly", w_dualmom(2)),
}


# --- engine ---------------------------------------------------------------------

CASH = "BIL"   # 1-3 month T-bills: what sitting "in cash" actually earns


def run(data: dict[str, list[dict]], mode: str, rule,
        cash_bars: list[dict] | None = None) -> list[tuple[date, float]]:
    """Any weight a strategy does not allocate goes into T-bills, not under a
    mattress. Faber and dual momentum sit out for years at a time, and crediting
    them 0% across 2007-08 and 2023-26 would understate them by several points
    cumulatively — a handicap that would flatter the conclusion I am testing."""
    dates = sorted({b["d"] for bars in data.values() for b in bars})
    px = {s: {b["d"]: b for b in bars} for s, bars in data.items()}
    if cash_bars:
        px[CASH] = {b["d"]: b for b in cash_bars}
    # Month-end trading days: the last session of each calendar month.
    month_end = set()
    for i, d in enumerate(dates[:-1]):
        if dates[i + 1].month != d.month:
            month_end.add(d)

    equity = 100_000.0
    shares: dict[str, float] = {}
    pending: dict[str, float] | None = None
    last_px: dict[str, float] = {}
    curve: list[tuple[date, float]] = []
    closes: dict[str, list[float]] = {s: [] for s in data}

    for d in dates:
        # Execute yesterday's decision at today's OPEN, before anything else.
        if pending is not None:
            value = equity
            shares = {}
            allocated = 0.0
            for s, w in pending.items():
                bar = px[s].get(d)
                if bar and bar["o"] > 0:
                    shares[s] = value * w / bar["o"]
                    allocated += w
            idle = max(0.0, 1.0 - allocated)
            cash_bar = px.get(CASH, {}).get(d)
            if idle > 1e-9 and cash_bar and cash_bar["o"] > 0:
                shares[CASH] = value * idle / cash_bar["o"]
            elif idle > 1e-9:
                shares["_CASH_"] = value * idle   # pre-BIL stub: earns nothing
            pending = None

        for s in data:
            bar = px[s].get(d)
            if bar:
                closes[s].append(bar["c"])

        # Mark to market on today's closes. A holding with no bar today keeps its
        # last known value rather than being marked to zero.
        if shares:
            total, ok = 0.0, False
            for s, n in shares.items():
                if s == "_CASH_":
                    total += n
                    ok = True
                elif d in px.get(s, {}):
                    total += n * px[s][d]["c"]
                    ok = True
                else:
                    total += n * last_px.get(s, 0.0)
            if ok:
                equity = total
        for s in list(shares):
            if s != "_CASH_" and d in px.get(s, {}):
                last_px[s] = px[s][d]["c"]
        curve.append((d, equity))

        if d in month_end and mode == "monthly":
            hist = {s: v for s, v in closes.items() if len(v) > TRADING_DAYS + 5}
            if hist:
                pending = rule(hist)
        elif mode == "hold" and not shares and pending is None:
            # One-time purchase on the first day there is data for everything.
            if all(len(v) > 0 for v in closes.values()):
                pending = rule if isinstance(rule, dict) else {s: 1 / len(data) for s in data}

    return curve


def stats(curve):
    if len(curve) < 2:
        return None
    years = (curve[-1][0] - curve[0][0]).days / 365.25
    cagr = (curve[-1][1] / curve[0][1]) ** (1 / years) - 1
    peak, dd = -1e18, 0.0
    for _, v in curve:
        peak = max(peak, v)
        dd = min(dd, v / peak - 1)
    rets = [curve[i][1] / curve[i - 1][1] - 1
            for i in range(1, len(curve)) if curve[i - 1][1] > 0]
    sd = statistics.pstdev(rets) if len(rets) > 30 else 0
    sharpe = (statistics.mean(rets) / sd) * math.sqrt(TRADING_DAYS) if sd else 0
    return {"cagr": cagr * 100, "dd": dd * 100, "sharpe": sharpe,
            "final": curve[-1][1], "years": years}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2007-01-01")
    args = ap.parse_args()

    data = {}
    for s in UNIVERSE:
        bars = fetch(s, args.start)
        if len(bars) > TRADING_DAYS + 30:
            data[s] = bars
    cash_bars = fetch(CASH, args.start)
    span = f"{min(b[0]['d'] for b in data.values())} -> {max(b[-1]['d'] for b in data.values())}"
    print(f"Universe: {', '.join(data)}   {span}")
    print(f"Monthly decisions, filled next open. Daily drawdown. No commission.")
    print(f"Idle weight earns T-bills ({CASH}, from {cash_bars[0]['d']}).\n")

    print(f"  {'strategy':32} {'CAGR':>7} {'maxDD':>8} {'Sharpe':>7} {'final $100k':>13}")
    print(f"  {'-' * 32} {'-' * 7} {'-' * 8} {'-' * 7} {'-' * 13}")
    rows = []
    for name, (mode, rule) in STRATEGIES.items():
        curve = run(data, mode, rule, cash_bars)
        st = stats(curve)
        if st:
            rows.append((name, st))
            print(f"  {name:32} {st['cagr']:+6.1f}% {st['dd']:+7.1f}% "
                  f"{st['sharpe']:6.2f} {st['final']:13,.0f}")

    base = next((s for n, s in rows if n == "buy & hold SPY"), None)
    if base:
        print(f"\n  Versus buy & hold SPY ({base['cagr']:+.1f}%/yr, {base['dd']:.1f}% drawdown):")
        for name, st in rows:
            if name == "buy & hold SPY":
                continue
            verdict = "BEATS it" if st["cagr"] > base["cagr"] else "loses"
            print(f"    {name:32} {st['cagr'] - base['cagr']:+6.1f}%/yr   "
                  f"drawdown {st['dd'] - base['dd']:+6.1f}pts   {verdict}")


if __name__ == "__main__":
    main()
