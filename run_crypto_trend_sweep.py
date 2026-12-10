"""
Does damping the whipsaw help, and does the help survive out of sample?

Two dampers, tested alone and together:
  BUFFER (hysteresis) — buy only above MA*(1+b), sell only below MA*(1-b). In
    between, keep whatever we already hold. A price sitting ON the average stops
    generating trades, which is the Feb-2025 problem exactly.
  WEEKLY — look once a week instead of daily. Crypto trades 24/7, so a daily
    check is a choice, not a requirement.

SELECTION RULE, stated before seeing the numbers: pick for FEWER TRADES and
stability across neighbouring parameters, not for the best out-of-sample return.
Picking the OOS winner is how the 50-day rule looked good last time.
"""
from __future__ import annotations

import json
import math
import urllib.request
from datetime import datetime, timezone

MA = 100
FEE = 0.0020
CASH_YIELD = 0.02


def fetch(symbol, start):
    t0 = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?period1={t0}&period2=9999999999&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "OpportunityScout"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    return {datetime.fromtimestamp(ts, tz=timezone.utc).date(): float(c)
            for ts, c in zip(res["timestamp"], q["close"]) if c is not None}


def sim(px, dates, buffer_pct, weekly, label):
    eq, pos, curve, trips = 1.0, 0, [], 0
    daily_cash = (1 + CASH_YIELD) ** (1 / 365.25) - 1
    for i, d in enumerate(dates):
        if i > 0:
            p0, p1 = px.get(dates[i - 1]), px.get(d)
            move = (p1 / p0 - 1) if p0 and p1 else 0.0
            eq *= 1 + pos * move + (1 - pos) * daily_cash
        curve.append((d, eq))

        if i < MA + 2:
            continue
        if weekly and d.weekday() != 0:        # Mondays only
            continue
        hist = dates[:i]
        last = px[hist[-1]]
        ma = sum(px[x] for x in hist[-MA:]) / MA
        want = pos                              # inside the band: do nothing
        if last > ma * (1 + buffer_pct):
            want = 1
        elif last < ma * (1 - buffer_pct):
            want = 0
        if want != pos:
            eq *= 1 - FEE
            trips += 0.5
            pos = want

    s, e = curve[0][1], curve[-1][1]
    days = (curve[-1][0] - curve[0][0]).days
    cagr = (e / s) ** (365.25 / days) - 1
    peak, mdd = s, 0.0
    for _, v in curve:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    r = [curve[i][1] / curve[i - 1][1] - 1 for i in range(1, len(curve))]
    mu = sum(r) / len(r)
    sd = math.sqrt(sum((x - mu) ** 2 for x in r) / len(r))
    yrs = days / 365.25
    return {"label": label, "cagr": cagr, "mdd": mdd,
            "calmar": cagr / abs(mdd) if mdd else 0,
            "sharpe": mu / sd * math.sqrt(365.25) if sd else 0,
            "trips": trips / yrs}


px = fetch("BTC-USD", "2014-09-01")
dates = sorted(px)
mid = dates[len(dates) // 2]

VARIANTS = [
    (0.00, False, "daily, no buffer  (baseline)"),
    (0.01, False, "daily + 1% buffer"),
    (0.02, False, "daily + 2% buffer"),
    (0.03, False, "daily + 3% buffer"),
    (0.05, False, "daily + 5% buffer"),
    (0.00, True,  "WEEKLY, no buffer"),
    (0.02, True,  "WEEKLY + 2% buffer"),
    (0.03, True,  "WEEKLY + 3% buffer"),
    (0.05, True,  "WEEKLY + 5% buffer"),
]


def report(title, ds):
    print(f"\n{'='*84}\n{title}  ({ds[0]} -> {ds[-1]})\n{'='*84}")
    print(f"  {'variant':32s} {'CAGR':>8s} {'maxDD':>8s} {'Calmar':>7s} "
          f"{'Sharpe':>7s} {'trips/yr':>9s}")
    for b, w, lbl in VARIANTS:
        r = sim(px, ds, b, w, lbl)
        print(f"  {r['label']:32s} {r['cagr']:+7.1%} {r['mdd']:+8.1%} "
              f"{r['calmar']:7.2f} {r['sharpe']:7.2f} {r['trips']:8.1f}")


report("FULL WINDOW", dates)
report("FIRST HALF (in sample)", [d for d in dates if d <= mid])
report("SECOND HALF (out of sample)", [d for d in dates if d > mid])
