"""
Is the live momentum configuration's edge real, or within the range of luck?

    python run_momentum_significance.py

The sweep (run_momentum_sweep.py) compared every variant against the
EQUAL-WEIGHT version of its own universe. That is the right control for "does
ranking add anything", but it is not the question that matters for money:
the alternative to running this is buying SPY. And it never put an error bar on
the result. This does both, for exactly the configuration that is live:

    top 5, 12-1 lookback, sector cap 3, no stop, monthly, 15bp a leg

Reports, out-of-sample (2018-06 → now) and over the full period:
  * CAGR and max drawdown for momentum, SPY, and the equal-weight universe
  * the monthly excess return over each benchmark, its t-statistic, and the
    share of months momentum won
  * a block bootstrap of the excess, so the uncertainty respects the fact that
    momentum's good and bad months come in runs

Uses the hindsight-trimmed universe, same as the sweep, so it measures the
tested strategy rather than one flattered by the 15 obvious winners.
"""
from __future__ import annotations

import math
import random
import statistics
from datetime import date

from run_momentum_sweep import HINDSIGHT, run_variant, spy_regime
from run_stock_strategy_test import equal_weight_universe, fetch, load, stats

MID = date(2018, 6, 1)


def monthly(curve):
    """Month-end values from a daily [(date, value)] curve."""
    out, last_m = [], None
    for d, v in curve:
        key = (d.year, d.month)
        if key != last_m and out:
            pass
        if out and out[-1][0] == key:
            out[-1] = (key, v)
        else:
            out.append((key, v))
        last_m = key
    return out


def rets(curve):
    m = monthly(curve)
    return {m[i][0]: m[i][1] / m[i - 1][1] - 1 for i in range(1, len(m))}


def spy_curve(lo=None):
    _, bars = fetch("SPY", "2010-01-01")
    bars = [b for b in bars if lo is None or b["d"] >= lo]
    if not bars:
        return []
    base = bars[0]["c"]
    return [(b["d"], 100_000.0 * b["c"] / base) for b in bars]


def tstat(xs):
    if len(xs) < 3:
        return 0.0
    sd = statistics.stdev(xs)
    return statistics.mean(xs) / (sd / math.sqrt(len(xs))) if sd else 0.0


def block_bootstrap(xs, block=6, n=4000, seed=7):
    """5th/50th/95th percentile of the ANNUALISED mean excess, resampling
    6-month blocks so streaks are kept intact."""
    rnd = random.Random(seed)
    if len(xs) < block * 2:
        return None
    means = []
    starts = list(range(len(xs) - block + 1))
    for _ in range(n):
        sample = []
        while len(sample) < len(xs):
            s = rnd.choice(starts)
            sample.extend(xs[s:s + block])
        means.append(statistics.mean(sample[:len(xs)]) * 12)
    means.sort()
    return means[int(n * .05)], means[int(n * .5)], means[int(n * .95)]


def curve_of(c):
    return [(d, v) for d, v in c] if c and not isinstance(c[0], dict) \
        else [(p["d"], p["v"]) for p in c]


def describe(label, mom, bench):
    rm, rb = rets(mom), rets(bench)
    keys = sorted(set(rm) & set(rb))
    ex = [rm[k] - rb[k] for k in keys]
    won = sum(1 for e in ex if e > 0)
    bs = block_bootstrap(ex)
    print(f"  vs {label:22s} mean excess {statistics.mean(ex) * 1200:+6.1f}%/yr  "
          f"t={tstat(ex):+.2f}  won {won}/{len(ex)} months ({won / len(ex):.0%})")
    if bs:
        lo, mid, hi = bs
        print(f"  {'':25s} bootstrap 90% range: {lo * 100:+.1f}% … {hi * 100:+.1f}%/yr"
              f"   {'(includes zero)' if lo < 0 < hi else ''}")


def main():
    print("Loading universe (hindsight-trimmed)…")
    data = {k: v for k, v in load("2010-01-01").items() if k not in HINDSIGHT}
    spy = spy_regime()
    print(f"{len(data)} names\n")

    for title, lo, hi in [("OUT OF SAMPLE  2018-06 → now", MID, None),
                          ("FULL PERIOD    2010 → now", None, None)]:
        mom = run_variant(data, spy, 5, "12-1", "none", 3, False, lo=lo, hi=hi)
        mom = curve_of(mom)
        sub = {s: [b for b in v if lo is None or b["d"] >= lo]
               for s, v in data.items()}
        ew = curve_of(equal_weight_universe(sub))
        sp = spy_curve(lo)
        # Align all three to the momentum curve's first trading day.
        start = mom[0][0]
        ew = [(d, v) for d, v in ew if d >= start]
        sp = [(d, v) for d, v in sp if d >= start]

        print(f"{'=' * 78}\n{title}\n{'=' * 78}")
        for name, c in (("momentum top5 (LIVE)", mom), ("SPY", sp),
                        ("equal-wt universe", ew)):
            s = stats(c)
            print(f"  {name:22s} CAGR {s['cagr']:+6.1f}%   maxDD {s['dd']:+6.1f}%   "
                  f"Sharpe {s['sharpe']:.2f}")
        print()
        describe("SPY", mom, sp)
        describe("equal-weight universe", mom, ew)
        print()


if __name__ == "__main__":
    main()
