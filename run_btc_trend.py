"""
The daily crypto trend check.

    python run_btc_trend.py                 # DRY RUN — prints the decision
    python run_btc_trend.py --probe         # confirm the Swyftx orderType codes
    python run_btc_trend.py --execute       # places orders

BROKER: ALPACA BY DEFAULT (BTCTREND_BROKER=swyftx switches venues).
Alpaca turned out to have crypto enabled on the account — crypto_status ACTIVE,
73 tradable pairs, all fractional, BTC/USD from about a dollar. That makes it the
better venue on three counts: the client is the one already carrying the equity
book, the order schema is published (no undocumented enum to guess at), and it
settles in USD, which is the currency the rule was tested in.

SEPARATE FROM THE MOMENTUM BOOK
  different workflow    btc-trend.yml on its own daily cron
  different ledger tag  strategy='btc_trend' (migration 009), so expectancy for
                        this book never blends into the other two
  different capital     BTCTREND_MAX_USD caps what this book may spend, and
                        BTCTREND_RESERVE_USD holds cash back from momentum

Sharing the Alpaca account means separation is no longer physical: it rests on
the universe filter in run_momentum_rebalance.broker_state(), which stops the
monthly rebalance selling a holding it did not buy, and on the cash reserve, so
the two books do not race each other for the same dollars. Both are smoke-checked.

WHAT IT DOES, ONCE A DAY
  1. pull completed daily closes for each configured asset
  2. hold if the last close is >3% above its 100-day average, sell if >3% below,
     and do nothing in between
  3. compare to what Swyftx actually holds, and place at most one order per asset

THE SIGNAL IS COMPUTED IN USD, THE TRADE HAPPENS IN AUD
Deliberate. The rule was backtested on USD closes, and AUD/USD drifting a few
percent over 100 days is noise that has nothing to do with whether crypto is
trending. Signalling on the tested series keeps the live rule the same rule;
execution is in AUD because that is what the account holds.

DEFAULTS TO DEMO. Live needs SWYFTX_LIVE=1 as well as --execute.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv(".env.local")

from btctrend import signal as sig
from btctrend.config import env, env_list

# One asset by default. Bitcoin is the strongest of the twelve tested — the only
# one where buy-and-hold itself compounded above +45% — and adding a second coin
# mostly adds correlation, not diversification. ETH also qualified (it cut the
# drawdown from -94% to -69%) so it is a one-word change, not a rebuild.
# Read through env_list, NOT os.environ.get: an unset repo variable reaches the
# job as an EMPTY STRING, which made the first live runs check zero assets.
ASSETS = env_list("BTCTREND_ASSETS", "BTC")

# Yahoo's symbol for the USD series the rule was tested on.
YAHOO = {"BTC": "BTC-USD", "ETH": "ETH-USD", "SOL": "SOL-USD",
         "ADA": "ADA-USD", "AVAX": "AVAX-USD", "LTC": "LTC-USD",
         "LINK": "LINK-USD", "BCH": "BCH-USD", "ATOM": "ATOM-USD"}

MIN_ORDER_AUD = 10.0        # below this the spread is most of the trade


def closes(asset: str) -> list[float]:
    """Completed daily closes, oldest first, EXCLUDING today's partial bar.

    Yahoo's last row for a 24/7 market is the bar still forming, and the tested
    rule decided on completed data only. Dropping it here is what keeps the live
    rule identical to the backtested one.
    """
    symbol = YAHOO.get(asset, f"{asset}-USD")
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           f"?interval=1d&range=1y")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "OpportunityScout"})
        with urllib.request.urlopen(req, timeout=20) as r:
            res = json.load(r)["chart"]["result"][0]
    except Exception as e:
        print(f"[btctrend] {asset}: price fetch failed ({e})")
        return []
    stamps = res.get("timestamp") or []
    raw = res["indicators"]["quote"][0]["close"]
    rows = [(ts, c) for ts, c in zip(stamps, raw) if c is not None]
    if rows:
        today = datetime.now(timezone.utc).date()
        last_day = datetime.fromtimestamp(rows[-1][0], tz=timezone.utc).date()
        if last_day >= today:
            rows = rows[:-1]
    return [float(c) for _, c in rows]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true", help="place orders")
    ap.add_argument("--probe", action="store_true",
                    help="read the Swyftx order history to confirm orderType codes")
    args = ap.parse_args()

    print(f"=== Crypto trend — {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC ===")
    print(f"rule: hold above the {sig.MA_DAYS}d average, cash below, "
          f"{sig.BUFFER:.0%} buffer either side")
    print(f"assets: {', '.join(ASSETS) or '(NONE)'}\n")
    if not ASSETS:
        # Fail the run, loudly. "Nothing to do today" over an empty list is the
        # silent-automation failure this book already had once: it reads exactly
        # like a strategy correctly sitting in cash.
        print("[btctrend] ERROR: no assets configured — refusing to report a "
              "check that checked nothing.")
        return 1

    which = env("BTCTREND_BROKER", "alpaca").lower()
    brk, live = None, True
    if which == "swyftx":
        from btctrend import swyftx
        brk = swyftx.broker()
        live = os.environ.get("SWYFTX_LIVE", "").strip() == "1"
        if args.probe:
            if brk is None:
                print("[btctrend] SWYFTX_API_KEY not set — nothing to probe.")
                return 1
            swyftx.probe(brk.cli)
            return 0
    else:
        from btctrend import alpaca_crypto
        brk = alpaca_crypto.broker()
        if args.probe:
            print("[btctrend] --probe only applies to Swyftx; Alpaca publishes "
                  "its order schema, so there is no enum to guess at.")
            return 0

    # --- what do we hold? ------------------------------------------------
    held: dict[str, float] = {}
    cash = 0.0
    if brk is None:
        print(f"[btctrend] {which} not configured — signal only, no holdings, "
              f"no orders.\n")
    else:
        try:
            st = brk.status()
            # THE GATE. Crypto is an account-level entitlement, so this is also
            # how the live account gets verified: a dry run prints it and an
            # --execute run refuses rather than firing an order that would be
            # rejected (or worse, half-work).
            if which != "swyftx":
                print(f"[btctrend] Alpaca {st.get('account')}: "
                      f"crypto_status={st.get('crypto_status')}, "
                      f"${st['cash']:,.2f} cash of ${st['equity']:,.2f} equity")
                if not st.get("enabled"):
                    print("[btctrend] crypto is NOT enabled on this account — "
                          "enable it in the Alpaca dashboard, or set "
                          "BTCTREND_BROKER=swyftx.")
                    if args.execute:
                        return 1
            cash = st["cash"]
            held = brk.holdings(ASSETS)
            print("[btctrend] held: " + (", ".join(
                f"{a} {q:.8f}" for a, q in held.items()) or "nothing") + "\n")
        except Exception as e:
            print(f"[btctrend] could not read the account ({e})")
            if args.execute:
                print("[btctrend] refusing to trade without knowing the balances.")
                return 1

    # --- decide ----------------------------------------------------------
    rows, acted = [], False
    for asset in ASSETS:
        series = closes(asset)
        holding = held.get(asset, 0.0) > 0
        info = sig.describe(series, holding)
        info.update(asset=asset, holding=holding, qty=held.get(asset, 0.0))
        rows.append(info)

        if not info.get("ready"):
            print(f"  {asset}: not enough history "
                  f"({info['closes']}/{info['need']} closes) — no decision")
            continue
        print(f"  {asset}: ${info['last']:,.2f} vs ${info['avg']:,.2f} avg "
              f"({info['pct_vs_avg']:+.2%}) — {info['zone']}")
        print(f"      band ${info['lower']:,.2f} … ${info['upper']:,.2f}   "
              f"{'HELD' if holding else 'in cash'}  →  {info['action'].upper()}")
        if info["action"] == "hold":
            move = info.get("to_buy_pct") if not holding else info.get("to_sell_pct")
            if move is not None:
                print(f"      needs {move:+.1%} to flip")

    actions = [r for r in rows if r.get("action") in ("buy", "sell")]

    def report(executed: bool):
        try:
            from paper_trader.notify import notify_btc_trend
            notify_btc_trend(rows, executed, live, bool(actions))
        except Exception as e:
            print(f"[btctrend] report email failed (soft): {e}")

    if not actions:
        print("\n[btctrend] nothing to do today.")
        report(executed=bool(args.execute))
        return 0

    print(f"\n[btctrend] {len(actions)} action(s): "
          + ", ".join(f"{r['action'].upper()} {r['asset']}" for r in actions))

    if not args.execute:
        print("[btctrend] DRY RUN — no orders placed. Pass --execute to trade.")
        report(executed=False)
        return 0
    if brk is None:
        print(f"[btctrend] --execute given but {which} is not configured. "
              f"Refusing to trade.")
        return 1

    from btctrend.execute import apply
    rc = apply(brk, actions, cash, len(ASSETS))
    report(executed=True)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
