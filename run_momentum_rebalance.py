"""
The monthly momentum rebalance.

    python run_momentum_rebalance.py              # DRY RUN — prints the plan
    python run_momentum_rebalance.py --execute    # places the orders

Execution is OFF unless --execute is passed. The MONTHLY WORKFLOW passes it, so
the scheduled run trades by itself — that is the point of automating it. A manual
dispatch defaults to a dry run, so poking the job by hand to see the plan can
never place an order by accident.

WHAT IT DOES, ONCE A MONTH
  1. pull daily closes for the universe
  2. rank by 12-1 momentum, take the top 5, at most 3 from a sector
  3. compare against what the broker actually holds
  4. sell what fell out, buy what came in, leave the rest alone

There is no stop loss, no profit target and no time limit, and that is the
tested design rather than an omission — see momentum/rank.py.

WHY FRACTIONAL SHARES ARE FINE HERE
We banned fractional orders in September because Alpaca forces them to DAY
time-in-force and will not accept a resting stop against them, which broke the
signal book's whole exit architecture. This strategy rests nothing at the broker:
it holds for a month and rebalances with market orders inside the session. The
objection does not apply, and fractional is what makes a 5-name portfolio
possible on a four-figure account — at $219 a slot, 8 of the current top 10 are
unbuyable whole.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv(".env.local")

from momentum import rank as mrank
from momentum.universe import UNIVERSE, sector_of

MIN_ORDER_USD = 1.00          # Alpaca's floor for a notional order
DRIFT_NOTE = "left alone (within the 25% band)"


def _closes(symbol: str) -> tuple[str, list[float]]:
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?interval=1d&range=2y")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "OpportunityScout"})
        with urllib.request.urlopen(req, timeout=20) as r:
            res = json.load(r)["chart"]["result"][0]
        return symbol, [c for c in res["indicators"]["quote"][0]["close"] if c]
    except Exception:
        return symbol, []


def load_prices() -> dict[str, list[float]]:
    out = {}
    with ThreadPoolExecutor(max_workers=12) as ex:
        for sym, closes in ex.map(_closes, UNIVERSE):
            if closes:
                out[sym] = closes
    return out


def broker_state():
    """(equity_usd, {ticker: market_value}) or None when the broker is off.

    ONLY returns holdings that are in the momentum universe. The plan sells
    everything held that is not in its target, so an unfiltered position list
    makes this job the owner of every asset in the account — and that is how a
    second strategy sharing the broker would get silently liquidated on the 1st
    of the month. Momentum may sell only what momentum could have bought.

    Anything excluded is printed rather than passed over in silence, because the
    other failure mode is just as bad: a name that genuinely belongs to this
    book getting dropped from the universe and quietly stranded.
    """
    from broker import alpaca
    cli = alpaca.client()
    if cli is None:
        return None
    acct = cli.get_account()
    positions = cli.get_positions()
    universe = set(UNIVERSE)
    held, foreign = {}, {}
    for p in positions:
        sym = p["symbol"]
        (held if sym in universe else foreign)[sym] = float(p["market_value"])
    equity = float(acct["portfolio_value"])
    if foreign:
        # Their value is in portfolio_value too, so leaving it in would size the
        # slots off capital this strategy does not own and over-commit the buys.
        equity -= sum(foreign.values())
        print("[momentum] not mine, leaving alone: " + ", ".join(
            f"{s} (${v:,.2f})" for s, v in sorted(foreign.items())))

    # The crypto trend book shares this Alpaca account, and it is in CASH most of
    # the time by design — it only holds while price is above its 100-day
    # average. Cash is indistinguishable from unallocated capital, so without a
    # reserve momentum would absorb the whole sleeve into equities and there
    # would be nothing left to buy with when the trend signal finally fired.
    # Reserving it is what makes "two strategies, one account" actually work.
    reserve = _reserve_usd()
    if reserve > 0:
        equity = max(0.0, equity - reserve)
        print(f"[momentum] holding ${reserve:,.2f} back for the crypto book")
    if foreign or reserve:
        print(f"[momentum] sizing against ${equity:,.2f}")
    return equity, held


def _reserve_usd() -> float:
    """Cash BTCTREND_RESERVE_USD keeps out of momentum's reach. 0 when unset.

    Pure and tiny so the smoke test can pin it: a parse slip here either starves
    momentum or quietly removes the crypto book's funding, and both are silent.
    """
    raw = os.environ.get("BTCTREND_RESERVE_USD", "").strip()
    if not raw:
        return 0.0
    try:
        return max(0.0, float(raw))
    except ValueError:
        # Reserve nothing rather than guess: over-reserving starves the book
        # that is actually live, and this value is only ever set by hand.
        print(f"[momentum] BTCTREND_RESERVE_USD={raw!r} is not a number "
              f"— reserving nothing")
        return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true", help="place orders")
    ap.add_argument("--equity", type=float,
                    help="pretend equity for a dry run with no broker configured")
    args = ap.parse_args()

    print(f"=== Momentum rebalance — {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC ===")
    print(f"rules: top {mrank.TOP}, max {mrank.SECTOR_CAP}/sector, "
          f"{mrank.LOOKBACK}d lookback skipping {mrank.SKIP}d, no stops\n")

    prices = load_prices()
    print(f"[momentum] {len(prices)}/{len(UNIVERSE)} tickers priced")
    target = mrank.select(prices)
    if not target:
        print("[momentum] nothing scoreable — aborting, no orders")
        return 1

    print(f"\n[momentum] target portfolio:")
    for i, (t, s) in enumerate(target, 1):
        print(f"  {i}. {t:6} {s * 100:+7.1f}%  [{sector_of(t)}]")

    runner_up = [r for r in mrank.rank(prices)[:12]
                 if r[0] not in {t for t, _ in target}][:3]
    if runner_up:
        print("  next in line: " + ", ".join(
            f"{t} ({s * 100:+.0f}%)" for t, s in runner_up))

    state = broker_state()
    if state is None:
        if args.equity is None:
            print("\n[momentum] broker disabled and no --equity given; "
                  "ranking only, no plan.")
            return 0
        equity, held = args.equity, {}
        print(f"\n[momentum] no broker — planning against a pretend "
              f"${equity:,.2f} and an empty book")
    else:
        equity, held = state
        print(f"\n[momentum] broker equity ${equity:,.2f}, "
              f"{len(held)} position(s) held")

    actions = mrank.plan([t for t, _ in target], held, equity)
    slot = equity / len(target)
    print(f"\n[momentum] plan (${slot:,.2f} a slot):")
    if not actions:
        print("  nothing to do — the book already matches the target")
    for ticker, a in sorted(actions.items(), key=lambda kv: kv[1]["action"]):
        if a["usd"] < MIN_ORDER_USD:
            continue
        print(f"  {a['action'].upper():5} {ticker:6} ${a['usd']:,.2f}")
    for ticker, _ in target:
        if ticker in held and ticker not in actions:
            print(f"  HOLD  {ticker:6} ${held[ticker]:,.2f}  {DRIFT_NOTE}")

    def _report(executed: bool):
        # The email IS the automation's output. Sent even when nothing changed,
        # because "no changes this month" is the report for a book nobody checks.
        try:
            from paper_trader.notify import notify_rebalance
            notify_rebalance(target, actions, equity, executed)
        except Exception as e:
            print(f"[momentum] report email failed (soft): {e}")

    if not args.execute:
        print("\n[momentum] DRY RUN — no orders placed. Pass --execute to trade.")
        _report(executed=False)
        return 0
    if state is None:
        print("\n[momentum] --execute given but the broker is not configured. "
              "Refusing to trade.")
        return 1

    from momentum.execute import apply_plan
    rc = apply_plan(actions, {t: sc for t, sc in target})
    if rc != 2:                      # 2 = market closed, nothing attempted
        _report(executed=True)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
