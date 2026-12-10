"""
Order placement for the crypto trend book.

Separated from the decision the same way momentum/execute.py is: importing this
module is the last step before anything trades, and run_btc_trend only imports it
after BOTH gates have passed (--execute, and a configured client).

SELLS GO FIRST. Same reason as the equity book — the account is cash, not margin,
so a buy placed before its funding sell has settled is simply rejected.

SIZE IS CAPPED, TWICE OVER. BTCTREND_MAX_AUD is a hard ceiling the sizer cannot
breach, and the order is additionally capped by the cash that actually exists.
The momentum book learnt that one expensively: sizing buys off pre-sell equity
meant the first order filled and the rest were rejected, leaving the book
concentrated in whatever came first alphabetically.
"""
from __future__ import annotations

import os

from btctrend import store
from btctrend.swyftx import SwyftxError

MIN_ORDER_AUD = 10.0


def _fx() -> float | None:
    """AUD->USD, for the record only. Never blocks a trade."""
    try:
        from paper_trader.exit import _fetch_fx_rate
        return _fetch_fx_rate() or None
    except Exception:
        return None


def budget_aud(cash_aud: float, n_assets: int) -> float:
    """What one slot may spend: equal weight, capped, never more than the cash.

    Pure so the smoke test can pin it down — this is the function standing
    between a configuration mistake and the whole account.
    """
    n = max(1, n_assets)
    cap = os.environ.get("BTCTREND_MAX_AUD", "").strip()
    pool = cash_aud
    if cap:
        try:
            pool = min(pool, float(cap))
        except ValueError:
            print(f"[btctrend/exec] BTCTREND_MAX_AUD={cap!r} is not a number "
                  f"— ignoring the cap is NOT safe, so treating it as 0")
            return 0.0
    # 0.5% back so a market fill a touch above the quote is not rejected outright.
    return max(0.0, (pool / n) * 0.995)


def apply(cli, actions: list[dict], cash_aud: float, n_assets: int) -> int:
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
            # Quantity denominated in the CRYPTO, so the whole holding goes.
            res = cli.market_order("sell", asset, qty, asset)
            print(f"[btctrend/exec] SOLD {asset} {qty:.8f} "
                  f"(order {res.get('orderUuid', '?')})")
            price = a.get("last")
            if price:
                store.record_exit(asset, price, fx)
        except SwyftxError as e:
            print(f"[btctrend/exec] SELL {asset} FAILED: {e}")
            failed += 1

    if sells and buys:
        print("[btctrend/exec] sells done; buying against the proceeds")
        try:
            cash_aud = cli.balances().get(cli.primary, cash_aud)
        except SwyftxError:
            pass           # keep the figure we came in with

    slot = budget_aud(cash_aud, n_assets)
    for a in buys:
        asset = a["asset"]
        if slot < MIN_ORDER_AUD:
            print(f"[btctrend/exec] BUY {asset} skipped — ${slot:,.2f} is below "
                  f"the ${MIN_ORDER_AUD:,.2f} minimum worth trading")
            continue
        try:
            # Quantity denominated in AUD, so this spends a fixed dollar amount
            # and Swyftx works out the fraction of a coin.
            res = cli.market_order("buy", asset, slot, cli.primary)
            print(f"[btctrend/exec] BOUGHT {asset} with ${slot:,.2f} AUD "
                  f"(order {res.get('orderUuid', '?')})")
            # Read the fill back off the broker rather than trusting the quote.
            filled_qty, price = _fill_from(res, slot)
            if filled_qty and price:
                store.record_entry(asset, filled_qty, price, fx)
            else:
                print(f"[btctrend/exec] {asset}: could not read the fill back — "
                      f"the ORDER went through, the ledger row is missing")
        except SwyftxError as e:
            print(f"[btctrend/exec] BUY {asset} FAILED: {e}")
            failed += 1

    print(f"[btctrend/exec] done — {len(sells)} sell(s), {len(buys)} buy(s), "
          f"{failed} failure(s)")
    return 1 if failed else 0


def _fill_from(res: dict, spent_aud: float) -> tuple[float | None, float | None]:
    """(quantity, price_aud) out of a Swyftx order response.

    The response nests an `order` object whose field names are documented but
    whose population on a market order is not, so every read is defensive and a
    miss costs the ledger row, never the trade.
    """
    order = res.get("order") if isinstance(res, dict) else None
    if not isinstance(order, dict):
        return None, None
    try:
        amount = float(order.get("amount") or 0)       # units of the crypto
        rate = float(order.get("rate") or 0)
    except (TypeError, ValueError):
        return None, None
    if amount <= 0:
        return None, None
    # `rate` is quoted per the pair's primary; derive the AUD price from what we
    # actually spent instead, which is unambiguous.
    price = spent_aud / amount if amount else (rate or None)
    return amount, price
