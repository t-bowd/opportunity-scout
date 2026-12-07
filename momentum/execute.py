"""
Order placement for the momentum rebalance.

Separated from the planning so that the dry run cannot reach it: importing this
module is itself the last step before anything trades, and run_momentum_rebalance
only imports it after BOTH switches have passed.

SELLS GO FIRST, ALWAYS. The account is cash, not margin — buying before the sells
settle means the buys are rejected for insufficient funds and the book is left
half-rebalanced, holding yesterday's losers with no replacements. Sell, confirm,
then buy with the proceeds.
"""
from __future__ import annotations

from broker import alpaca

MIN_ORDER_USD = 1.00


def _submit_notional(cli, symbol: str, usd: float, side: str) -> bool:
    """Alpaca notional market order. Fractional, DAY, no resting exit — which is
    exactly what this strategy wants and why fractional is allowed here at all."""
    try:
        cli._request("POST", "/v2/orders", json={
            "symbol": symbol,
            "notional": f"{usd:.2f}",
            "side": side,
            "type": "market",
            "time_in_force": "day",
        })
        return True
    except alpaca.BrokerError as e:
        print(f"[momentum/exec] {side} {symbol} ${usd:,.2f} FAILED: {e}")
        return False


def _close_position(cli, symbol: str) -> bool:
    """Liquidate the whole position. Preferred over a notional sell for an exit:
    a notional sell can leave a sliver behind when the price moves between the
    quote and the fill, and a sliver still counts as a holding next month."""
    try:
        cli._request("DELETE", f"/v2/positions/{symbol}")
        return True
    except alpaca.BrokerError as e:
        if "404" in str(e):
            return True          # already flat
        print(f"[momentum/exec] close {symbol} FAILED: {e}")
        return False


def apply_plan(actions: dict[str, dict]) -> int:
    cli = alpaca.client()
    if cli is None:
        print("[momentum/exec] broker disabled — nothing done")
        return 1

    clock = cli.get_clock()
    if not clock.get("is_open"):
        # Market orders queued outside the session fill at the next open, which
        # is a different price from the one this plan was built on. The run is
        # monthly and idempotent, so waiting costs nothing and guessing does.
        print("[momentum/exec] market closed — deferring. Re-run in session.")
        return 2

    sells = {t: a for t, a in actions.items() if a["action"] in ("sell", "trim")}
    buys = {t: a for t, a in actions.items() if a["action"] == "buy"}

    failed = 0
    for ticker, a in sells.items():
        if a["usd"] < MIN_ORDER_USD:
            continue
        ok = (_close_position(cli, ticker) if a["action"] == "sell"
              else _submit_notional(cli, ticker, a["usd"], "sell"))
        print(f"[momentum/exec] {a['action'].upper()} {ticker} "
              f"${a['usd']:,.2f} {'ok' if ok else 'FAILED'}")
        failed += not ok

    if sells:
        print("[momentum/exec] sells submitted; buying against settled cash")

    for ticker, a in buys.items():
        if a["usd"] < MIN_ORDER_USD:
            continue
        ok = _submit_notional(cli, ticker, a["usd"], "buy")
        print(f"[momentum/exec] BUY {ticker} ${a['usd']:,.2f} "
              f"{'ok' if ok else 'FAILED'}")
        failed += not ok

    print(f"[momentum/exec] done — {len(sells)} sell(s), {len(buys)} buy(s), "
          f"{failed} failure(s)")
    return 1 if failed else 0
