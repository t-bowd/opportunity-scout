"""
Sweep the momentum variants — and guard against fooling ourselves while doing it.

    python run_momentum_sweep.py

THE DANGER THIS SCRIPT IS BUILT AROUND
Trying 144 combinations and reporting the best one is not research, it is
shopping. With that many tries, the top result is roughly what you would expect
from luck alone even if every variant were worthless. So the sweep is scored
two ways and only the second one counts:

  IN-SAMPLE   best over 2010-2018. This number is meaningless on its own.
  OUT-OF-SAMPLE  what that same configuration then did over 2018-2026, chosen
              before seeing it. This is the only honest estimate.

If the in-sample winner falls apart out-of-sample, the sweep found noise. The
baseline (plain 12-1, top10, no filters) is reported alongside so improvements
are measured against it rather than against zero.

WHAT IS VARIED
  regime filter   hold nothing while SPY is below its 200-day average
  sector cap      at most N names from one sector
  stop loss       none / fixed / trailing, checked daily between rebalances
  lookback        12-1, 6-1, 3-1 months
  top N           5 or 10

Everything runs on the HINDSIGHT-TRIMMED universe with trading costs charged, so
these figures sit on the honest baseline, not the flattering one.
"""
from __future__ import annotations

import math
import statistics
from datetime import date
from itertools import product

from run_stock_strategy_test import (
    load, fetch, stats, month_ends, equal_weight_universe, COST_BPS, TRADING_DAYS,
)

HINDSIGHT = {"NVDA", "TSLA", "AAPL", "AMD", "META", "AVGO", "NFLX", "MSFT",
             "AMZN", "GOOGL", "CRWD", "PANW", "ENPH", "FSLR", "PLUG"}

SECTORS = {
    **{t: "tech" for t in "ORCL SAP NOW ZS DDOG NET SNOW MDB TEAM WDAY VEEV OKTA "
       "TWLO ZM DOCU ADBE CRM ACN IBM CSCO TXN QCOM INTC HPQ HPE DELL WDC STX "
       "NTAP JNPR NOK ERIC MU AMAT LRCX KLAC ADI MRVL ON SWKS QRVO TER V MA".split()},
    **{t: "comms" for t in "T VZ CMCSA DIS PARA WBD EA TTWO ROKU SNAP PINS".split()},
    **{t: "consumer" for t in "WMT PG COST KO PEP MCD NKE SBUX MDLZ TJX YUM CMG DRI "
       "TGT DG DLTR ROST BURL GPS M JWN KSS BBY ULTA LULU CL KMB GIS K HSY SJM CAG "
       "CPB TAP STZ KHC HD LOW BKNG MAR HLT CCL RCL UBER LYFT ABNB DASH".split()},
    **{t: "financial" for t in "JPM BAC MS GS WFC C USB PNC TFC SCHW BLK SPGI ICE "
       "CME COF DFS SYF ALLY AXP CB MMC BRK-B".split()},
    **{t: "health" for t in "JNJ UNH ABBV PFE MRK TMO ABT DHR GILD VRTX ISRG REGN "
       "ZTS SYK BDX CI CVS WBA MCK COR HCA ELV HUM CNC DVA UHS".split()},
    **{t: "energy" for t in "XOM CVX OXY COP SLB HAL DVN EOG PSX VLO MPC KMI WMB".split()},
    **{t: "industrial" for t in "RTX HON CAT BA DE UNP NSC FDX GM F DAL UAL AAL ITW "
       "EMR ETN NOC LMT GD LHX TDG HWM TXT ADP".split()},
    **{t: "materials" for t in "LIN APD SHW NUE STLD X CLF FCX NEM AA MOS CF".split()},
    **{t: "utility" for t in "NEE SO DUK XEL AEP D EXC SRE PEG ED WEC ES PLD".split()},
}

LOOKBACKS = {"12-1": (12 * 21, 21), "6-1": (6 * 21, 21), "3-1": (3 * 21, 21)}
STOPS = {"none": None, "fix15": ("fix", 15.0), "fix25": ("fix", 25.0),
         "trail20": ("trail", 20.0)}


def run_variant(data, spy_closes, top, lookback, stop, sector_cap, regime,
                lo: date | None = None, hi: date | None = None,
                equity0=100_000.0, cost_bps=COST_BPS):
    """One configuration. Daily marking, monthly ranking, stops checked daily."""
    back, skip = LOOKBACKS[lookback]
    # The ranking needs `back` days of history BEFORE it can pick anything. If the
    # window is sliced first, the strategy sits in cash for the first year of every
    # sub-period while the benchmark compounds — which silently penalised every
    # configuration in this sweep by a full year and made a real edge look like a
    # loss. So: keep ALL history for computing the ranking, and only trade and
    # record inside the window.
    bars = {s: [b for b in v if hi is None or b["d"] < hi] for s, v in data.items()}
    bars = {s: v for s, v in bars.items() if len(v) > back + 40}
    if not bars:
        return None
    dates = sorted({b["d"] for v in bars.values() for b in v})
    px = {s: {b["d"]: b for b in v} for s, v in bars.items()}
    closes: dict[str, list[float]] = {s: [] for s in bars}
    me = month_ends(dates)

    equity, cash, held, pending = equity0, equity0, {}, None
    prev = {}
    curve = []
    for d in dates:
        live = lo is None or d >= lo      # inside the measured window?
        if pending is not None and live:
            value = equity
            new = {}
            for s in pending:
                bar = px[s].get(d)
                if bar and bar["o"] > 0:
                    new[s] = {"n": value / len(pending) / bar["o"],
                              "fill": bar["o"], "peak": bar["o"]}
            spent = sum(v["n"] * v["fill"] for v in new.values())
            turn = spent + sum(p["n"] * px[s][d]["o"]
                               for s, p in prev.items() if d in px[s])
            cash = value - spent - turn * cost_bps / 10_000.0
            held, prev, pending = new, {s: dict(v) for s, v in new.items()}, None

        for s in bars:
            bar = px[s].get(d)
            if bar:
                closes[s].append(bar["c"])

        # Stops, checked between rebalances. Sold to cash until the next rank.
        if STOPS[stop]:
            kind, pct = STOPS[stop]
            for s in list(held):
                bar = px[s].get(d)
                if not bar:
                    continue
                held[s]["peak"] = max(held[s]["peak"], bar["c"])
                ref = held[s]["fill"] if kind == "fix" else held[s]["peak"]
                if bar["c"] < ref * (1 - pct / 100):
                    cash += held[s]["n"] * bar["c"] * (1 - cost_bps / 10_000.0)
                    del held[s]

        mv = sum(v["n"] * px[s][d]["c"] for s, v in held.items() if d in px[s])
        if held or cash:
            equity = mv + cash
        if live:
            curve.append((d, equity))

        if d in me:
            risk_on = True
            if regime:
                sp = spy_closes.get(d)
                risk_on = bool(sp and sp[0] > sp[1])   # price vs its 200d average
            if not risk_on:
                pending = []
            else:
                ranked = []
                for s, series in closes.items():
                    if len(series) > back + 1 and d in px[s]:
                        p0, p1 = series[-back - 1], series[-skip - 1]
                        if p0 > 0:
                            ranked.append((s, p1 / p0 - 1))
                ranked.sort(key=lambda x: -x[1])
                picked, per_sector = [], {}
                for s, _ in ranked:
                    sec = SECTORS.get(s, "other")
                    if sector_cap and per_sector.get(sec, 0) >= sector_cap:
                        continue
                    picked.append(s)
                    per_sector[sec] = per_sector.get(sec, 0) + 1
                    if len(picked) == top:
                        break
                pending = picked
    return curve


def spy_regime(start="2010-01-01"):
    """date -> (close, 200-day average) so the filter needs no look-ahead."""
    _, bars = fetch("SPY", start)
    out, window = {}, []
    for b in bars:
        window.append(b["c"])
        if len(window) > 200:
            window.pop(0)
        if len(window) == 200:
            out[b["d"]] = (b["c"], statistics.mean(window))
    return out


def main():
    print("Loading universe…")
    data = {k: v for k, v in load("2010-01-01").items() if k not in HINDSIGHT}
    spy = spy_regime()
    print(f"{len(data)} names (hindsight-trimmed), costs {COST_BPS:.0f}bp a leg\n")

    MID = date(2018, 6, 1)
    combos = list(product([5, 10], LOOKBACKS, STOPS, [None, 2, 3], [False, True]))
    print(f"Testing {len(combos)} configurations in-sample (2010-2018), "
          f"then checking the winners out-of-sample (2018-2026)…\n")

    ew_in = stats(equal_weight_universe(
        {s: [b for b in v if b["d"] < MID] for s, v in data.items()}))
    ew_out = stats(equal_weight_universe(
        {s: [b for b in v if b["d"] >= MID] for s, v in data.items()}))

    results = []
    for top, lb, stop, cap, regime in combos:
        c_in = run_variant(data, spy, top, lb, stop, cap, regime, hi=MID)
        c_out = run_variant(data, spy, top, lb, stop, cap, regime, lo=MID)
        s_in, s_out = stats(c_in) if c_in else None, stats(c_out) if c_out else None
        if s_in and s_out:
            results.append({
                "name": f"top{top} {lb} stop={stop} cap={cap or '-'} "
                        f"regime={'on' if regime else 'off'}",
                "in": s_in["cagr"] - ew_in["cagr"],
                "out": s_out["cagr"] - ew_out["cagr"],
                "dd_out": s_out["dd"], "sharpe_out": s_out["sharpe"],
            })

    base = next((r for r in results
                 if r["name"] == "top10 12-1 stop=none cap=- regime=off"), None)

    results.sort(key=lambda r: -r["in"])
    print(f"  {'configuration':52} {'IN gap':>7} {'OUT gap':>8} {'OUT dd':>8} {'OUT Sh':>7}")
    print(f"  {'-' * 52} {'-' * 7} {'-' * 8} {'-' * 8} {'-' * 7}")
    print("  TOP 10 CHOSEN ON 2010-2018, scored on 2018-2026:")
    for r in results[:10]:
        print(f"  {r['name']:52} {r['in']:+6.1f}% {r['out']:+7.1f}% "
              f"{r['dd_out']:+7.1f}% {r['sharpe_out']:6.2f}")

    if base:
        print(f"\n  PLAIN BASELINE (no sweep, chosen in advance):")
        print(f"  {base['name']:52} {base['in']:+6.1f}% {base['out']:+7.1f}% "
              f"{base['dd_out']:+7.1f}% {base['sharpe_out']:6.2f}")
        rank = sorted(results, key=lambda r: -r["out"]).index(base) + 1
        print(f"  baseline's rank out-of-sample: {rank}/{len(results)}")

    winner = results[0]
    print(f"\n  The in-sample winner kept {winner['out'] / winner['in'] * 100:.0f}% "
          f"of its edge out-of-sample." if winner["in"] else "")
    carried = sum(1 for r in results[:10] if r["out"] > 0)
    print(f"  {carried}/10 of the in-sample best stayed positive out-of-sample.")
    print(f"  median OUT gap across ALL {len(results)} configurations: "
          f"{statistics.median(r['out'] for r in results):+.1f}%")
    print("\n  If the median config beats the benchmark, the EDGE is real and the\n"
          "  sweep is just noise on top. If only the sweep winners do, it is the\n"
          "  sweep that is fooling us.")


if __name__ == "__main__":
    main()
