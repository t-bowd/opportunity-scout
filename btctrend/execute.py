"""
Order placement for the crypto trend book.

Separated from the decision the same way momentum/execute.py is: importing this
module is the last step before anything trades, and run_btc_trend only imports it
after every gate has passed.

Works against a BROKER ADAPTER (btctrend/alpaca_crypto.py, btctrend/swyftx.py),
so the rule and the plumbing stay independent and the adapter is the only thing
that has to know a venue's quirks.

SELLS GO FIRST. The account is cash, not margin, so a buy placed before its
funding sell has settled is simply rejected.

SIZE IS CAPPED THREE WAYS: an equal-weight slot, a hard BTCTREND_MAX_AUD/USD
ceiling, and the cash that actually exists. The momentum book learnt the last one
expensively — sizing buys off pre-sell equity meant the first order filled and
the rest were rejected, leaving the book concentrated in whatever came first.
"""
from __future__ import annotations

import os

from btctrend import store

MIN_ORDER_USD = 5.0        # below this the spread is most of the trade


def _fx() -> float | None:
    """AUD->USD, for the record only. Never blocks a trade."""
    try:
        from paper_trader.exit import _fetch_fx_rate
        return _fetch_fx_rate() or None
    except Exception:
        return None


def budget(cash: float, n_assets: int) -> float:
    """What one slot may spend: equal weight, capped, never more than the cash.

    Pure so the smoke test can pin it down — this function is what stands between
    a configuration mistake and the whole account. Reads BTCTREND_MAX_AUD (the
    original name, kept so an existing repo variable does not silently stop
    working) or BTCTREND_MAX_USD.
    """
    n = max(1, n_assets)
    pool = cash
    for var in ("BTCTREND_MAX_USD", "BTCTREND_MAX_AUD"):
        cap = os.environ.get(var, "").strip()
        if not cap:
            continue
        try:
            pool = min(pool, float(cap))
        except ValueError:
            # Ignoring an unparseable cap would UNCAP the account, so fail closed.
            print(f"[btctrend/exec] {var}={cap!r} is not a number — failing "
                  f"closed rather than trading uncapped")
            return 0.0
    # 0.5% back so a market fill a touch above the quote is not rejected.
    return max(0.0, (pool / n) * 0.995)


def apply(brk, actions: list[dict], cash: float, n_assets: int) -> int:
    """Place one order per action. Returns 0 if everything worked."""
    fx = _fx()
    failed = 0
    sells = [a for a in actions if a["action"] == "sell"]
    buys = [a for a in actions if a["action"] == "buy"]

    for a in sells:
        asset, qty = a["asset"], a.get("qty", 0.0)
        if qty <= 0:
            print(f"[btctrend/exec] {asset}: nothing held, skipping sell")
            continue
        try:
            order = brk.sell_qty(asset, qty)
            filled_qty, price = brk.fill(order)
            print(f"[btctrend/exec] SOLD {asset} {filled_qty or qty:.8f}"
                  + (f" @ ${price:,.2f}" if price else " (fill unconfirmed)"))
            if price:
                store.record_exit(asset, price, fx)
            else:
                print(f"[btctrend/exec] {asset}: fill not confirmed — the ORDER "
                      f"went through, the ledger row is missing")
        except Exception as e:
            print(f"[btctrend/exec] SELL {asset} FAILED: {e}")
            failed += 1

    if sells and buys:
        print("[btctrend/exec] sells done; buying against the proceeds")
        try:
            cash = brk.cash()
        except Exception:
            pass           # keep the figure we came in with

    slot = budget(cash, n_assets)
    for a in buys:
        asset = a["asset"]
        if slot < MIN_ORDER_USD:
            print(f"[btctrend/exec] BUY {asset} skipped — ${slot:,.2f} is below "
                  f"the ${MIN_ORDER_USD:,.2f} minimum worth trading")
            continue
        try:
            order = brk.buy_notional(asset, slot)
            filled_qty, price = brk.fill(order)
            print(f"[btctrend/exec] BOUGHT {asset} with ${slot:,.2f}"
                  + (f" — {filled_qty:.8f} @ ${price:,.2f}" if price else
                     " (fill unconfirmed)"))
            if filled_qty and price:
                store.record_entry(asset, filled_qty, price, fx)
            else:
                print(f"[btctrend/exec] {asset}: fill not confirmed — the ORDER "
                      f"went through, the ledger row is missing")
        except Exception as e:
            print(f"[btctrend/exec] BUY {asset} FAILED: {e}")
            failed += 1

    print(f"[btctrend/exec] done — {len(sells)} sell(s), {len(buys)} buy(s), "
          f"{failed} failure(s)")
    return 1 if failed else 0
