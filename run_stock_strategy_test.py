"""
Do either of the two serious individual-stock anomalies survive an honest test?

    python run_stock_strategy_test.py
    python run_stock_strategy_test.py --start 2010-01-01 --tops 5,10,20

WHAT IS TESTED
  1. CROSS-SECTIONAL MOMENTUM (Jegadeesh & Titman 1993). Each month, rank the
     universe by return over the last 12 months SKIPPING the most recent one
     (the "12-1" convention — the skip exists because the latest month reverses),
     hold the top N equally, rebalance monthly. The most replicated individual-
     stock anomaly there is.
  2. POST-EVENT DRIFT, as a price-only PROXY for post-earnings drift. A real
     PEAD test needs earnings dates and surprise figures we do not have a source
     for, so this stands in: a stock that gaps up hard on heavy volume (what an
     earnings beat looks like in price) is bought the next open and held. It is
     a proxy and is labelled as one — a positive result here is a reason to go
     buy earnings data, not a reason to trade.

THE BIAS THAT RUINS TESTS LIKE THIS
Ranking today's index members over past years only tests companies that survived
and stayed in the index. That alone can manufacture several points a year of
return that was never available to anyone. There is no free point-in-time
constituent list, so this handles it two ways:
  * the universe deliberately includes well-known DECLINERS, not just winners;
  * the headline benchmark is equal-weight buy-and-hold of THE SAME UNIVERSE, so
    the bias inflates the strategy and the benchmark alike and the GAP between
    them stays meaningful even though the absolute figures do not.
Read the gap, not the CAGR. SPY is shown too, as the outside reference.

ACCOUNT REALITY
Figures are run fractionally at $100k (does the edge exist?) and again with
whole shares at $1,095 (can this account hold it?). Those are different
questions and the second is where a four-figure account usually dies.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, date

# Large/mid-cap US names with long history. Deliberately includes chronic
# underperformers and broken former giants (GE, INTC, WBA, PARA, F, M, GPS, NOK,
# LUMN, BBY ...) so the universe is not a list of things that obviously worked.
UNIVERSE = """
AAPL MSFT AMZN GOOGL META NVDA TSLA BRK-B JPM V JNJ WMT PG MA UNH HD BAC XOM
CVX ABBV PFE KO PEP COST MRK TMO AVGO CSCO ACN MCD ABT CRM DHR ADBE LIN NKE
TXN NEE PM UNP MS RTX LOW INTC HON QCOM AMD IBM GS CAT BA SBUX DE AXP BKNG
GILD ADP MDLZ TJX VRTX ISRG REGN CB ZTS MMC SYK BDX CI SO DUK PLD APD SHW
ITW EMR ETN NSC FDX GM F DAL UAL AAL CCL RCL MAR HLT YUM CMG DRI
T VZ CMCSA DIS NFLX PARA WBD EA TTWO ROKU SNAP PINS UBER LYFT ABNB DASH
ORCL SAP NOW PANW CRWD ZS DDOG NET SNOW MDB TEAM WDAY VEEV OKTA TWLO ZM DOCU
MU AMAT LRCX KLAC ADI MRVL ON SWKS QRVO TER ENPH FSLR PLUG
WFC C USB PNC TFC SCHW BLK SPGI ICE CME COF DFS SYF ALLY
CVS WBA MCK COR HCA ELV HUM CNC DVA UHS
NOC LMT GD LHX TDG HWM TXT
XEL AEP D EXC SRE PEG ED WEC ES
CL KMB GIS K HSY SJM CAG CPB TAP STZ KHC
TGT DG DLTR ROST BURL GPS M JWN KSS BBY ULTA LULU
NUE STLD X CLF FCX NEM AA MOS CF
OXY COP SLB HAL DVN EOG PSX VLO MPC KMI WMB
LUMN NOK ERIC HPQ HPE DELL WDC STX NTAP JNPR
""".split()

TRADING_DAYS = 252
MOM_LOOKBACK = 12 * 21       # 12 months
MOM_SKIP = 21                # skip the most recent month (short-term reversal)
GAP_PCT = 6.0                # "earnings-shaped" one-day jump
GAP_HOLD = 60                # calendar days held after the gap


def fetch(symbol: str, start: str) -> tuple[str, list[dict]]:
    t0 = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?period1={t0}&period2=9999999999&interval=1d")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "OpportunityScout"})
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.load(r)["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        rows = []
        for ts, o, c, v in zip(res["timestamp"], q["open"], q["close"], q["volume"]):
            if o is None or c is None:
                continue
            rows.append({"d": datetime.fromtimestamp(ts, tz=timezone.utc).date(),
                         "o": float(o), "c": float(c), "v": float(v or 0)})
        rows.sort(key=lambda b: b["d"])
        return symbol, rows
    except Exception:
        return symbol, []


def load(start: str) -> dict[str, list[dict]]:
    out = {}
    with ThreadPoolExecutor(max_workers=12) as ex:
        for sym, rows in ex.map(lambda s: fetch(s, start), UNIVERSE):
            if len(rows) > MOM_LOOKBACK + 60:
                out[sym] = rows
    return out


# --- shared stats ---------------------------------------------------------------

def stats(curve):
    if len(curve) < 2 or curve[0][1] <= 0:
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
    return {"cagr": cagr * 100, "dd": dd * 100,
            "sharpe": (statistics.mean(rets) / sd) * math.sqrt(TRADING_DAYS) if sd else 0,
            "final": curve[-1][1]}


def month_ends(dates: list[date]) -> set[date]:
    return {d for i, d in enumerate(dates[:-1]) if dates[i + 1].month != d.month}


# --- 1. cross-sectional momentum -------------------------------------------------

# Round-trip cost per name per rebalance. Alpaca charges no commission, but the
# spread and the slippage of a market order are real, and momentum top5 turns the
# book over ~12 times a year. 15bp each way is a fair retail estimate on liquid
# large caps; it is the cost, not the commission, that decides whether a
# high-turnover strategy survives contact with a broker.
COST_BPS = 15.0


def momentum(data, top: int, equity0=100_000.0, whole_shares=False,
             cost_bps: float = COST_BPS):
    cash = equity0
    dates = sorted({b["d"] for bars in data.values() for b in bars})
    px = {s: {b["d"]: b for b in bars} for s, bars in data.items()}
    hist: dict[str, list[float]] = {s: [] for s in data}
    me = month_ends(dates)

    equity, shares, pending = equity0, {}, None
    prev_shares: dict = {}
    curve, held_counts = [], []
    for d in dates:
        if pending is not None:
            value = equity
            shares = {}
            for s in pending:
                bar = px[s].get(d)
                if bar and bar["o"] > 0:
                    n = value / len(pending) / bar["o"]
                    n = math.floor(n) if whole_shares else n
                    if n > 0:
                        shares[s] = n
            spent = sum(n * px[s][d]["o"] for s, n in shares.items())
            # Charge both legs of the turnover: selling the old book and buying
            # the new one. Names held through a rebalance are charged too, which
            # slightly overstates the cost and keeps the result conservative.
            turnover = spent + sum(
                n * px[s][d]["o"] for s, n in prev_shares.items() if d in px[s])
            cash = value - spent - turnover * cost_bps / 10_000.0
            prev_shares = dict(shares)
            pending = None

        for s in data:
            bar = px[s].get(d)
            if bar:
                hist[s].append(bar["c"])

        if shares:
            mv = sum(n * px[s][d]["c"] for s, n in shares.items() if d in px[s])
            if mv > 0:
                equity = mv + cash
        curve.append((d, equity))
        held_counts.append(len(shares))

        if d in me:
            ranked = []
            for s, series in hist.items():
                if len(series) > MOM_LOOKBACK + 1 and d in px[s]:
                    past = series[-MOM_LOOKBACK - 1]
                    recent = series[-MOM_SKIP - 1]
                    if past > 0:
                        ranked.append((s, recent / past - 1))
            if ranked:
                ranked.sort(key=lambda x: -x[1])
                pending = [s for s, _ in ranked[:top]]
    return curve, held_counts


# --- 2. post-event drift proxy ---------------------------------------------------

def gap_drift(data, equity0=100_000.0, max_positions=10):
    """Buy the open after an 'earnings-shaped' jump, hold GAP_HOLD days.

    Equal-dollar slots so one name cannot dominate. This is a PROXY: it cannot
    tell an earnings beat from a takeover rumour or a short squeeze, which is
    exactly why a win here would only justify buying real earnings data.
    """
    dates = sorted({b["d"] for bars in data.values() for b in bars})
    px = {s: {b["d"]: b for b in bars} for s, bars in data.items()}
    idx = {s: {b["d"]: i for i, b in enumerate(bars)} for s, bars in data.items()}

    equity = equity0
    open_pos: dict[str, dict] = {}
    cash = equity0
    curve, trades = [], []
    for d in dates:
        for s in list(open_pos):
            p = open_pos[s]
            bar = px[s].get(d)
            if bar and (d - p["entry"]).days >= GAP_HOLD:
                cash += p["shares"] * bar["o"]
                trades.append(bar["o"] / p["fill"] - 1)
                del open_pos[s]

        for s, bars in data.items():
            if s in open_pos or len(open_pos) >= max_positions:
                continue
            i = idx[s].get(d)
            if not i or i < 21:
                continue
            prev, cur = bars[i - 1], bars[i]
            if prev["c"] <= 0:
                continue
            jump = (cur["o"] / prev["c"] - 1) * 100
            avg_v = statistics.mean(b["v"] for b in bars[i - 21:i]) or 1
            if jump >= GAP_PCT and cur["v"] > 1.5 * avg_v:
                slot = (cash + sum(
                    p["shares"] * (px[t].get(d, {"c": p["fill"]})["c"])
                    for t, p in open_pos.items())) / max_positions
                slot = min(slot, cash)
                if slot > 0 and cur["o"] > 0:
                    n = slot / cur["o"]
                    cash -= n * cur["o"]
                    open_pos[s] = {"shares": n, "fill": cur["o"], "entry": d}

        mv = sum(p["shares"] * px[s][d]["c"] for s, p in open_pos.items() if d in px[s])
        equity = cash + mv
        curve.append((d, equity))
    return curve, trades


# --- benchmarks ------------------------------------------------------------------

def equal_weight_universe(data, equity0=100_000.0):
    dates = sorted({b["d"] for bars in data.values() for b in bars})
    px = {s: {b["d"]: b for b in bars} for s, bars in data.items()}
    start = dates[0]
    live = [s for s in data if start in px[s]]
    shares = {s: equity0 / len(live) / px[s][start]["c"] for s in live}
    return [(d, sum(n * px[s][d]["c"] for s, n in shares.items() if d in px[s]))
            for d in dates]


def line(name, st, base=None):
    if not st:
        print(f"  {name:38} no data")
        return
    gap = f"{st['cagr'] - base['cagr']:+6.1f}" if base else "     —"
    print(f"  {name:38} {st['cagr']:+6.1f}% {st['dd']:+7.1f}% {st['sharpe']:6.2f} "
          f"{st['final']:12,.0f} {gap:>7}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2010-01-01")
    ap.add_argument("--tops", default="5,10,20")
    args = ap.parse_args()

    print("Loading universe…")
    data = load(args.start)
    spy = dict([fetch("SPY", args.start)])
    print(f"{len(data)}/{len(UNIVERSE)} tickers with usable history, "
          f"{min(b[0]['d'] for b in data.values())} -> {max(b[-1]['d'] for b in data.values())}\n")

    print(f"  {'strategy':38} {'CAGR':>7} {'maxDD':>8} {'Sharpe':>6} "
          f"{'final $100k':>12} {'vs EW':>7}")
    print(f"  {'-' * 38} {'-' * 7} {'-' * 8} {'-' * 6} {'-' * 12} {'-' * 7}")

    ew = stats(equal_weight_universe(data))
    line("equal-weight universe (BENCHMARK)", ew)
    line("buy & hold SPY", stats(equal_weight_universe(spy)), ew)
    print()

    for top in [int(x) for x in args.tops.split(",")]:
        curve, _ = momentum(data, top)
        line(f"momentum top{top} (fractional, $100k)", stats(curve), ew)

    print()
    curve, trades = gap_drift(data)
    st = stats(curve)
    line(f"post-event drift proxy ({len(trades)} trades)", st, ew)
    if trades:
        wins = sum(1 for t in trades if t > 0)
        print(f"  {'':38} avg trade {statistics.mean(trades) * 100:+.1f}%, "
              f"{wins / len(trades) * 100:.0f}% winners")

    print(f"\n  Account reality — whole shares on $1,095:")
    for top in [int(x) for x in args.tops.split(",")]:
        curve, held = momentum(data, top, equity0=1095.0, whole_shares=True)
        st = stats(curve)
        if st:
            print(f"    momentum top{top:<3} CAGR {st['cagr']:+6.1f}%  "
                  f"(fractional-at-$100k comparison above)  "
                  f"avg names actually held {statistics.mean(held):.1f}/{top}")

    # THE DECISIVE CHECK. The EW benchmark absorbs survivorship bias only for a
    # diversified portfolio. A top-5 ranking concentrates precisely INTO the
    # era's mega-winners, every one of which is in this universe because it won.
    # Drop them: if the edge is real it survives, if it was hindsight it collapses.
    HINDSIGHT = {"NVDA", "TSLA", "AAPL", "AMD", "META", "AVGO", "NFLX", "MSFT",
                 "AMZN", "GOOGL", "CRWD", "PANW", "ENPH", "FSLR", "PLUG"}
    trimmed = {k: v for k, v in data.items() if k not in HINDSIGHT}
    print(f"\n  Hindsight check — same test, {len(HINDSIGHT & set(data))} known "
          f"mega-winners of this era removed ({len(trimmed)} names left):")
    ew2 = stats(equal_weight_universe(trimmed))
    print(f"    {'equal-weight (trimmed) BENCHMARK':36} {ew2['cagr']:+6.1f}%")
    for top in [int(x) for x in args.tops.split(",")]:
        st = stats(momentum(trimmed, top)[0])
        print(f"    {'momentum top' + str(top):36} {st['cagr']:+6.1f}%   "
              f"vs EW {st['cagr'] - ew2['cagr']:+6.1f}   "
              f"(was {[s2 for s2 in [None]] and ''}"
              f"maxDD {st['dd']:+.1f}%)")

    # Does the edge hold in both halves, or is it one lucky stretch?
    mid = "2018-06-01"
    print(f"\n  Stability — first half vs second half (split {mid}):")
    for label, lo, hi in (("2010-2018", args.start, mid), ("2018-2026", mid, None)):
        sub = {k: [b for b in v
                   if (b["d"] >= date.fromisoformat(lo))
                   and (hi is None or b["d"] < date.fromisoformat(hi))]
               for k, v in data.items()}
        sub = {k: v for k, v in sub.items() if len(v) > MOM_LOOKBACK + 60}
        if not sub:
            continue
        e = stats(equal_weight_universe(sub))
        st = stats(momentum(sub, 10)[0])
        if e and st:
            print(f"    {label}   momentum top10 {st['cagr']:+6.1f}%   "
                  f"EW {e['cagr']:+6.1f}%   gap {st['cagr'] - e['cagr']:+6.1f}")

    print("\n  Read the 'vs EW' column, not the CAGR: the universe is today's "
          "survivors,\n  so every absolute figure here is inflated — but the "
          "benchmark is inflated\n  by the same bias, so the gap is the honest part.")


if __name__ == "__main__":
    main()
