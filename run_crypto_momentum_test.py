"""
Does the momentum model transfer to crypto? Same discipline as the equity sweep:
decisions use only prior-day closes, costs charged on every turnover, and the
window is split in half so an in-sample win has to survive out-of-sample.

Benchmarks are the honest ones: buy-and-hold BITCOIN (the thing anyone would
actually do instead) and equal-weight buy-and-hold of the same universe.
"""
from __future__ import annotations

import json
import math
import urllib.request
from datetime import datetime, timezone

# Universe deliberately includes the CASUALTIES, not just today's winners.
# A top-5 picked out of survivors only is a backtest of hindsight.
UNIVERSE = [
    "BTC-USD", "ETH-USD", "XRP-USD", "LTC-USD", "BCH-USD", "ADA-USD",
    "DOGE-USD", "LINK-USD", "XLM-USD", "ETC-USD", "XMR-USD", "EOS-USD",
    "BSV-USD", "TRX-USD", "SOL-USD", "DOT-USD", "AVAX-USD", "ATOM-USD",
    "ALGO-USD", "FIL-USD",
]
START = "2017-01-01"
FEE = 0.0020           # Alpaca crypto taker fee, per side
TOP = 5


def fetch(symbol: str, start: str) -> dict:
    t0 = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?period1={t0}&period2=9999999999&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "OpportunityScout"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.load(r)["chart"]["result"][0]
    except Exception as e:
        print(f"  !! {symbol}: {e}")
        return {}
    q = res["indicators"]["quote"][0]
    out = {}
    for ts, c in zip(res["timestamp"], q["close"]):
        if c is None:
            continue
        out[datetime.fromtimestamp(ts, tz=timezone.utc).date()] = float(c)
    return out


def metrics(curve: list[tuple], label: str) -> dict:
    """CAGR, max drawdown and Sharpe from a dated equity curve."""
    if len(curve) < 2:
        return {}
    start_v, end_v = curve[0][1], curve[-1][1]
    days = (curve[-1][0] - curve[0][0]).days
    cagr = (end_v / start_v) ** (365.25 / days) - 1 if days > 0 and start_v > 0 else 0.0
    peak, mdd = start_v, 0.0
    for _, v in curve:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    rets = [curve[i][1] / curve[i - 1][1] - 1 for i in range(1, len(curve))
            if curve[i - 1][1] > 0]
    mu = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / len(rets)) if len(rets) > 1 else 0.0
    sharpe = (mu / sd * math.sqrt(365.25)) if sd > 0 else 0.0
    return {"label": label, "cagr": cagr, "mdd": mdd, "sharpe": sharpe,
            "mult": end_v / start_v}


def run(prices: dict, dates: list, lookback: int, skip: int, top: int,
        ma_filter: int | None, label: str) -> list[tuple]:
    """Monthly cross-sectional momentum. ma_filter>0 adds a per-asset trend gate:
    a name must also be above its own N-day average to be held."""
    equity, held, curve = 1.0, {}, []
    warm = lookback + skip + 2

    for i, d in enumerate(dates):
        # Mark the book to today BEFORE any decision, using yesterday's weights.
        if i > 0 and held:
            grow = 0.0
            for sym, w in held.items():
                p0, p1 = prices[sym].get(dates[i - 1]), prices[sym].get(d)
                grow += w * (p1 / p0 if p0 and p1 else 1.0)
            grow += 1.0 - sum(held.values())          # the cash sleeve
            equity *= grow
        curve.append((d, equity))

        if i < warm or d.day > 3 or (i > 0 and dates[i - 1].month == d.month):
            continue                                   # rebalance once a month

        # Rank on data strictly BEFORE today.
        hist = dates[:i]
        ranked = []
        for sym in prices:
            then = hist[-(lookback + skip)] if len(hist) >= lookback + skip else None
            recent = hist[-skip - 1] if skip and len(hist) > skip else hist[-1]
            p0, p1 = prices[sym].get(then), prices[sym].get(recent)
            if not p0 or not p1:
                continue
            if ma_filter:
                window = [prices[sym][x] for x in hist[-ma_filter:] if x in prices[sym]]
                last = prices[sym].get(hist[-1])
                if len(window) < ma_filter * 0.8 or not last:
                    continue
                if last < sum(window) / len(window):
                    continue                           # below its own trend
            ranked.append((p1 / p0 - 1, sym))
        ranked.sort(reverse=True)
        picks = [s for r, s in ranked[:top] if r > 0]

        new = {s: 1.0 / top for s in picks}            # equal weight, rest cash
        turnover = sum(abs(new.get(s, 0) - held.get(s, 0))
                       for s in set(new) | set(held))
        equity *= 1 - turnover * FEE
        held = new

    return curve


def hold(prices: dict, dates: list, syms: list) -> list[tuple]:
    """Equal-weight buy and hold, no rebalancing — what you get for doing nothing."""
    syms = [s for s in syms if s in prices and prices[s].get(dates[0])]
    if not syms:
        return []
    units = {s: (1.0 / len(syms)) / prices[s][dates[0]] for s in syms}
    curve, last = [], {s: prices[s][dates[0]] for s in syms}
    for d in dates:
        v = 0.0
        for s in syms:
            last[s] = prices[s].get(d, last[s])
            v += units[s] * last[s]
        curve.append((d, v))
    return curve


print("Fetching...")
prices = {}
for sym in UNIVERSE:
    bars = fetch(sym, START)
    if len(bars) > 400:
        prices[sym] = bars
        print(f"  {sym:10s} {len(bars):5d} bars  {min(bars)} -> {max(bars)}")

all_dates = sorted({d for p in prices.values() for d in p})
mid = all_dates[len(all_dates) // 2]
print(f"\n{len(prices)} assets, {len(all_dates)} days, "
      f"{all_dates[0]} -> {all_dates[-1]}   (split at {mid})")


def report(title: str, dates: list):
    print(f"\n{'='*78}\n{title}  ({dates[0]} -> {dates[-1]})\n{'='*78}")
    rows = [metrics(hold(prices, dates, ["BTC-USD"]), "buy & hold BITCOIN"),
            metrics(hold(prices, dates, list(prices)), "buy & hold all (equal wt)")]
    for lb, sk, mf, name in [
        (365, 30, None, "x-sec top5 12-1"),
        (90, 7, None, "x-sec top5 3m-1w"),
        (180, 30, None, "x-sec top5 6-1"),
        (365, 30, 200, "x-sec top5 12-1 + 200d trend gate"),
        (90, 7, 100, "x-sec top5 3m-1w + 100d trend gate"),
    ]:
        rows.append(metrics(run(prices, dates, lb, sk, TOP, mf, name), name))
    rows = [r for r in rows if r]
    print(f"  {'strategy':38s} {'CAGR':>8s} {'maxDD':>8s} {'Sharpe':>7s} {'x':>8s}")
    for r in sorted(rows, key=lambda r: -r["cagr"]):
        print(f"  {r['label']:38s} {r['cagr']:+7.1%} {r['mdd']:+8.1%} "
              f"{r['sharpe']:7.2f} {r['mult']:7.1f}x")


report("FULL WINDOW", all_dates)
report("FIRST HALF (in sample)", [d for d in all_dates if d <= mid])
report("SECOND HALF (out of sample)", [d for d in all_dates if d > mid])
