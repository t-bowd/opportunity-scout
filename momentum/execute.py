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
_CLOSE_TRIES = 4
_CLOSE_SLEEP = 2.0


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


def _release_held_shares(cli, symbol: str) -> int:
    """Cancel any order resting at the broker against this position.

    A resting stop-loss RESERVES the shares it protects. Every position the
    signal book opened has one, covering the FULL quantity, so Alpaca answers a
    liquidation with 403 available=0 / held_for_orders=<qty> and the exit never
    happens. That is exactly what broke the first live momentum rebalance:
    9 of 10 sells failed, the buys then ran out of cash, and the book was left
    half-changed.

    Momentum rests nothing, so an open order on a name we are exiting always
    belongs to the strategy being retired — cancelling it IS the handover.
    """
    try:
        orders = cli.list_open_orders(symbol)
    except alpaca.BrokerError as e:
        print(f"[momentum/exec] {symbol}: could not list open orders ({e})")
        return 0

    n = 0
    for o in orders:
        oid = o.get("id")
        if not oid:
            continue
        try:
            cli.cancel_order(oid)
            n += 1
        except alpaca.BrokerError as e:
            # 422 "not cancelable" = it reached a terminal state between the
            # list and the cancel, which releases the hold anyway.
            print(f"[momentum/exec] {symbol}: cancel {oid} failed ({e})")
    if n:
        print(f"[momentum/exec] {symbol}: cancelled {n} resting order(s) "
              f"holding the shares")
    return n


def _close(cli, symbol: str) -> dict | None:
    """Liquidate the whole position. Preferred over a notional sell for an exit:
    a notional sell can leave a sliver behind when the price moves between quote
    and fill, and a sliver still counts as a holding next month.

    Cancels resting orders first, then retries: the broker releases a hold
    asynchronously, so the shares are not always free the instant the cancel
    returns.
    """
    _release_held_shares(cli, symbol)

    last = ""
    for attempt in range(_CLOSE_TRIES):
        try:
            o = cli._request("DELETE", f"/v2/positions/{symbol}")
            return _await_fill(cli, o["id"]) if o and "id" in o else None
        except alpaca.BrokerError as e:
            last = str(e)
            if "404" in last:
                return None      # already flat
            if "insufficient qty" not in last:
                break            # not a hold — retrying will not help
            if attempt < _CLOSE_TRIES - 1:
                time.sleep(_CLOSE_SLEEP)
                _release_held_shares(cli, symbol)
    print(f"[momentum/exec] close {symbol} FAILED: {last}")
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

    failed += _apply_buys(cli, buys, scores, fx)
    print(f"[momentum/exec] done — {len(sells)} sell(s), {len(buys)} buy(s), "
          f"{failed} failure(s) in all")
    return 1 if failed else 0


def _scale_to_buying_power(cli, buys: dict[str, dict]) -> dict[str, dict]:
    """Re-size the buys against the cash that actually exists.

    The plan is drawn against equity. A sell that failed, a fill below the
    quote, or a position already part-sold all leave less cash than that, and
    firing the planned amount then means the FIRST buys fill and the rest are
    rejected for insufficient buying power — the book ends up concentrated in
    whichever names happen to come first, which is not the strategy. Scaling
    keeps it equal-weight at whatever size the account can afford.
    """
    wanted = sum(a["usd"] for a in buys.values() if a["usd"] >= MIN_ORDER_USD)
    if wanted <= 0:
        return buys
    try:
        power = float(cli.get_account().get("buying_power") or 0)
    except (alpaca.BrokerError, TypeError, ValueError, AttributeError):
        return buys                  # cannot tell — behave as before
    # Leave a sliver behind: a market buy can fill a cent above the quote.
    usable = power * 0.995
    if usable >= wanted:
        return buys
    scale = usable / wanted
    print(f"[momentum/exec] buying power ${power:,.2f} < planned "
          f"${wanted:,.2f} — scaling each buy to {scale:.1%}")
    return {t: {**a, "usd": a["usd"] * scale} for t, a in buys.items()}


def _apply_buys(cli, buys: dict[str, dict], scores: dict[str, float],
                fx: float) -> int:
    """Place the buy side. Returns the number that failed."""
    buys = _scale_to_buying_power(cli, buys)
    failed = 0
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

    print(f"[momentum/exec] {len(buys)} buy(s), {failed} failure(s)")
    return failed
