"""
Alpaca crypto adapter — the DEFAULT broker for the trend book.

Preferred over Swyftx for three concrete reasons:
  * the client underneath is the one already carrying the equity book, so it is
    tested in production rather than written this week
  * Alpaca publishes its order schema, which removes the single real risk in the
    Swyftx path: an undocumented orderType enum where a wrong value does not
    error, it places a different valid order on possibly the opposite side
  * it settles in USD, and the rule was backtested on USD closes — so signal and
    execution are in the same currency instead of separated by AUD/USD drift

Confirmed against the account and the docs (2026-12-11):
  crypto_status ACTIVE, crypto_tier 1, 73 tradable pairs, all fractional
  BTC/USD min_order 0.000020427  (~$1), ETH/USD min_order 0.000676453
  crypto supports market / limit / stop_limit, time_in_force gtc or ioc,
  and fractional orders by either notional or qty

TWO ALPACA QUIRKS THIS HANDLES
  time_in_force must be gtc or ioc. 'day' is what the equity book uses and it is
  INVALID here — the order is simply rejected.
  Orders take "BTC/USD" but /v2/positions reports the same holding as "BTCUSD".
  Treating those as different assets would make the book think it holds nothing
  and buy a second time, every single day.

THE COST OF USING ALPACA: shared cash with the momentum book. The two strategies
now live in one account, so separation is no longer physical — it rests on the
universe filter in run_momentum_rebalance.broker_state() and on the cash reserve
(BTCTREND_RESERVE_USD). Both are smoke-checked. See CRYPTO_TREND.md.
"""
from __future__ import annotations

from broker import alpaca

# Crypto never closes, so there is no clock gate here on purpose — unlike the
# equity path, which must defer when the session is shut.
TIF = "gtc"


def pair(asset: str) -> str:
    """BTC -> BTC/USD, the form /v2/orders expects."""
    a = asset.upper()
    return a if "/" in a else f"{a}/USD"


def bare(symbol: str) -> str:
    """BTCUSD or BTC/USD -> BTC, so positions and orders agree on the asset."""
    s = symbol.upper().replace("/", "")
    for quote in ("USDT", "USDC", "USD", "BTC"):
        if s.endswith(quote) and len(s) > len(quote):
            return s[: -len(quote)]
    return s


class AlpacaCryptoBroker:
    name = "alpaca"
    primary = "USD"

    def __init__(self, cli):
        self.cli = cli

    # --- gate ------------------------------------------------------------
    def status(self) -> dict:
        acct = self.cli.get_account()
        return {
            "crypto_status": acct.get("crypto_status"),
            "enabled": str(acct.get("crypto_status", "")).upper() == "ACTIVE",
            "cash": float(acct.get("cash") or 0),
            "equity": float(acct.get("portfolio_value") or 0),
            "account": acct.get("account_number"),
        }

    # --- reads -----------------------------------------------------------
    def holdings(self, assets: list[str]) -> dict[str, float]:
        """asset -> quantity held, for the assets we care about."""
        out = {a.upper(): 0.0 for a in assets}
        for p in self.cli.get_positions():
            if p.get("asset_class") != "crypto":
                continue
            key = bare(p["symbol"])
            if key in out:
                out[key] = float(p.get("qty") or 0)
        return out

    def cash(self) -> float:
        return self.status()["cash"]

    # --- writes ----------------------------------------------------------
    def buy_notional(self, asset: str, usd: float) -> dict:
        body = {
            "symbol": pair(asset),
            "notional": f"{usd:.2f}",
            "side": "buy",
            "type": "market",
            "time_in_force": TIF,
        }
        print(f"[btctrend/alpaca] POST /v2/orders {body}")
        return self.cli._request("POST", "/v2/orders", json=body)

    def sell_qty(self, asset: str, qty: float) -> dict:
        body = {
            "symbol": pair(asset),
            "qty": f"{qty:.9f}".rstrip("0").rstrip("."),
            "side": "sell",
            "type": "market",
            "time_in_force": TIF,
        }
        print(f"[btctrend/alpaca] POST /v2/orders {body}")
        return self.cli._request("POST", "/v2/orders", json=body)

    def fill(self, order: dict) -> tuple[float | None, float | None]:
        """(quantity, price) read back off the broker, not off our intent."""
        import time
        oid = order.get("id")
        if not oid:
            return None, None
        for _ in range(10):
            try:
                o = self.cli.get_order(oid)
            except alpaca.BrokerError:
                return None, None
            if o.get("status") == "filled":
                try:
                    return (float(o.get("filled_qty") or 0),
                            float(o.get("filled_avg_price") or 0))
                except (TypeError, ValueError):
                    return None, None
            if o.get("status") in ("canceled", "cancelled", "expired", "rejected"):
                return None, None
            time.sleep(1.5)
        return None, None      # slow fill is still a fill; record nothing


def broker():
    """An Alpaca crypto broker, or None when Alpaca is not configured."""
    cli = alpaca.client()
    return AlpacaCryptoBroker(cli) if cli is not None else None
