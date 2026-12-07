"""
Order placement for the momentum rebalance.

Separated from the planning so the dry run cannot reach it: importing this module
is itself the last step before anything trades, and run_momentum_rebalance only
imports it after BOTH switches have passed.

SELLS GO FIRST, ALWAYS. The account is cash, not margin — buying before the sells
settle means the buys are rejected for insufficient funds and the book is left
half-rebalanced, holding last month's losers with no replacements.

Everything recorded is read back from the BROKER after the fill. A notional order
fills in fractions at whatever price the market gave, so recording the intended
dollar amount would put a number in the ledger that never happened.
"""
from __future__ import annotations

import time

from broker import alpaca
from momentum import store

MIN_ORDER_USD = 1.00
_FILL_TRIES = 10
_FILL_SLEEP = 1.5


def _await_fill(cli, order_id: str) -> dict | None:
    """Poll until the order fills. None if it is rejected, cancelled or slow.

    A None here is NOT 'the trade did not happen' — a slow fill is still a fill.
    So the caller records nothing and the next monthly run reconciles the book
    against the broker, rather than guessing a price into the ledger.
    """
    for _ in range(_FILL_TRIES):
        try:
            o = cli.get_order(order_id)
        except alpaca.BrokerError:
            return None
        if o.get("status") == "filled":
            return o
        if o.get("status") in ("canceled", "cancelled", "expired", "rejected"):
            return None
        time.sleep(_FILL_SLEEP)
    return None


def _notional(cli, symbol: str, usd: float, side: str) -> dict | None:
    try:
        o = cli._request("POST", "/v2/orders", json={
            "symbol": symbol,
            "notional": f"{usd:.2f}",
            "side": side,
            "type": "market",
            "time_in_force": "day",
        })
        return _await_fill(cli, o["id"])
    except (alpaca.BrokerError, KeyError) as e:
        print(f"[momentum/exec] {side} {symbol} ${usd:,.2f} FAILED: {e}")
        return None


def _close(cli, symbol: str) -> dict | None:
    """Liquidate the whole position. Preferred over a notional sell for an exit:
    a notional sell can leave a sliver behind when the price moves between quote
    and fill, and a sliver still counts as a holding next month."""
    try:
        o = cli._request("DELETE", f"/v2/positions/{symbol}")
        return _await_fill(cli, o["id"]) if o and "id" in o else None
    except alpaca.BrokerError as e:
        if "404" in str(e):
            return None          # already flat
        print(f"[momentum/exec] close {symbol} FAILED: {e}")
        return None


def apply_plan(actions: dict[str, dict], scores: dict[str, float] | None = None) -> int:
    cli = alpaca.client()
    if cli is None:
        print("[momentum/exec] broker disabled — nothing done")
        return 1

    clock = cli.get_clock()
    if not clock.get("is_open"):
        # A market order queued outside the session fills at the next open, which
        # is a different price from the one this plan was built on. The job is
        # monthly and idempotent, so waiting costs nothing and guessing does.
        print("[momentum/exec] market closed — deferring. Re-run in session.")
        return 2

    from paper_trader.exit import _fetch_fx_rate
    fx = _fetch_fx_rate() or 0.0
    scores = scores or {}

    sells = {t: a for t, a in actions.items() if a["action"] in ("sell", "trim")}
    buys = {t: a for t, a in actions.items() if a["action"] == "buy"}

    failed = 0
    for ticker, a in sells.items():
        if a["usd"] < MIN_ORDER_USD:
            continue
        o = (_close(cli, ticker) if a["action"] == "sell"
             else _notional(cli, ticker, a["usd"], "sell"))
        if o:
            px = float(o.get("filled_avg_price") or 0)
            print(f"[momentum/exec] {a['action'].upper()} {ticker} "
                  f"{o.get('filled_qty')} @ ${px:.2f}")
            if a["action"] == "sell":
                store.record_exit(ticker, px, fx)
        else:
            print(f"[momentum/exec] {a['action'].upper()} {ticker} "
                  f"${a['usd']:,.2f} FAILED or unconfirmed")
            failed += 1

    if sells:
        print("[momentum/exec] sells done; buying against the proceeds")

    for ticker, a in buys.items():
        if a["usd"] < MIN_ORDER_USD:
            continue
        o = _notional(cli, ticker, a["usd"], "buy")
        if o:
            qty = float(o.get("filled_qty") or 0)
            px = float(o.get("filled_avg_price") or 0)
            print(f"[momentum/exec] BUY {ticker} {qty:.6f} @ ${px:.2f}")
            if qty > 0 and px > 0:
                store.record_entry(ticker, qty, px, fx, scores.get(ticker))
        else:
            print(f"[momentum/exec] BUY {ticker} ${a['usd']:,.2f} "
                  f"FAILED or unconfirmed")
            failed += 1

    print(f"[momentum/exec] done — {len(sells)} sell(s), {len(buys)} buy(s), "
          f"{failed} failure(s)")
    return 1 if failed else 0
