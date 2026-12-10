"""
Does the chosen rule (100d MA, 3% buffer, daily check) work on anything besides
Bitcoin? Each coin is judged against ITS OWN buy-and-hold, because the question
is not "which coin went up most" but "does the trend rule add anything here".

A rule that only works on one asset out of twelve is a rule fitted to that
asset. What we want to see is the SAME sign of effect across most of them.
"""
from __future__ import annotations

import json
import math
import urllib.request
from datetime import datetime, timezone

MA, BUFFER, FEE, CASH_YIELD = 100, 0.03, 0.0020, 0.02

COINS = ["BTC-USD", "ETH-USD", "SOL-USD", "LTC-USD", "XRP-USD", "ADA-USD",
         "LINK-USD", "DOGE-USD", "BCH-USD", "AVAX-USD", "ATOM-USD", "XMR-USD"]


def fetch(symbol, start="2014-09-01"):
    t0 = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?period1={t0}&period2=9999999999&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "OpportunityScout"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.load(r)["chart"]["result"][0]
    except Exception:
        return {}
    q = res["indicators"]["quote"][0]
    return {datetime.fromtimestamp(ts, tz=timezone.utc).date(): float(c)
            for ts, c in zip(res["timestamp"], q["close"]) if c is not None}


def stats(curve):
    s, e = curve[0][1], curve[-1][1]
    days = (curve[-1][0] - curve[0][0]).days
    cagr = (e / s) ** (365.25 / days) - 1 if days > 0 else 0.0
    peak, mdd = s, 0.0
    for _, v in curve:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    return cagr, mdd, (cagr / abs(mdd) if mdd else 0.0)


def simulate(px, dates, trend: bool):
    eq, pos, curve = 1.0, (0 if trend else 1), []
    daily_cash = (1 + CASH_YIELD) ** (1 / 365.25) - 1
    for i, d in enumerate(dates):
        if i > 0:
            p0, p1 = px.get(dates[i - 1]), px.get(d)
            move = (p1 / p0 - 1) if p0 and p1 else 0.0
            eq *= 1 + pos * move + (1 - pos) * daily_cash
        curve.append((d, eq))
        if not trend or i < MA + 2:
            continue
        hist = dates[:i]
        last, ma = px[hist[-1]], sum(px[x] for x in hist[-MA:]) / MA
        want = pos
        if last > ma * (1 + BUFFER):
            want = 1
        elif last < ma * (1 - BUFFER):
            want = 0
        if want != pos:
            eq *= 1 - FEE
            pos = want
    return curve


print(f"100d MA, {BUFFER:.0%} buffer, daily, {FEE:.2%}/side\n")
print(f"  {'coin':9s} {'from':>11s} | {'HOLD cagr':>10s} {'ddown':>7s} | "
      f"{'TREND cagr':>11s} {'ddown':>7s} | {'Δcagr':>7s} {'Δddown':>7s} {'verdict':>9s}")

helps, hurts = 0, 0
for c in COINS:
    px = fetch(c)
    dates = sorted(px)
    if len(dates) < MA + 500:
        print(f"  {c:9s}  (too little history)")
        continue
    hc, hd, _ = stats(simulate(px, dates, False))
    tc, td, _ = stats(simulate(px, dates, True))
    # "Helps" = cuts the drawdown without giving up more than a little return.
    better = (td - hd > 0.05) and (tc - hc > -0.05)
    helps += better
    hurts += not better
    print(f"  {c:9s} {dates[0]!s:>11s} | {hc:+9.1%} {hd:+7.1%} | "
          f"{tc:+10.1%} {td:+7.1%} | {tc-hc:+6.1%} {td-hd:+6.1%} "
          f"{'HELPS' if better else '-':>9s}")

print(f"\n  helps on {helps}/{helps+hurts} coins")
