"""
Swyftx REST client — only the five calls this strategy needs.

Schema confirmed against https://docs.swyftx.com.au (API v1.297.4, Beta):
  POST /auth/refresh/    {"apiKey": "..."} -> {"accessToken", "scope"}; no auth
                         needed to call it, and tokens last a week.
  GET  /markets/assets/  [{"id","code","minimum_order","minimum_order_increment",...}]
  GET  /user/balance/    [{"assetId", "availableBalance"}]   scope app.account.balance
  POST /orders/          {primary, secondary, quantity, assetQuantity, orderType}
                         -> {orderUuid, order{...}, processed}   scope app.orders.create
  GET  /orders/          past orders — used only to confirm the orderType mapping

DEMO BY DEFAULT. The base URL is https://api.demo.swyftx.com.au unless
SWYFTX_LIVE=1 is set. Swyftx's own docs say to validate against demo and then
trial live with a small amount, and an unverified enum (below) makes that advice
load-bearing rather than polite.

⚠️ THE ORDER TYPE CODES ARE NOT IN THE PUBLIC DOCS.
The request schema types `orderType` only as "number or number or string", and
the one worked example sends "1" alongside a limit trigger. The prose names
LIMIT_BUY / STOP_LIMIT_BUY / LIMIT_SELL / STOP_LIMIT_SELL, which says the string
form exists, but no page lists the market-order values. Getting this wrong does
not fail loudly — it places a DIFFERENT, VALID order, potentially the opposite
side. So:
  * the values live in ORDER_TYPES below, overridable by env, and
  * `probe()` reads your own order history and prints the order_type each past
    order actually used, which settles the mapping from your own data, and
  * nothing here should touch the live base URL until a demo order has round
    tripped and `probe()` agrees.
Treat the defaults as a hypothesis, not a fact.
"""
from __future__ import annotations

import json
import os

from btctrend.config import env
import urllib.error
import urllib.request

DEMO_BASE = "https://api.demo.swyftx.com.au"
LIVE_BASE = "https://api.swyftx.com.au"

# A real User-Agent is REQUIRED on most endpoints. Generic on purpose: it names
# the tool, never the user.
USER_AGENT = "OpportunityScout/1.0"

# Hypothesis, not documented fact — see the warning above.
ORDER_TYPES = {
    "buy": env("SWYFTX_ORDERTYPE_MARKET_BUY", "MARKET_BUY"),
    "sell": env("SWYFTX_ORDERTYPE_MARKET_SELL", "MARKET_SELL"),
}


class SwyftxError(RuntimeError):
    pass


class SwyftxClient:
    def __init__(self, api_key: str, base_url: str, primary: str = "AUD"):
        self.api_key = api_key
        self.base = base_url.rstrip("/")
        self.primary = primary.upper()
        self._token: str | None = None
        self._assets: dict | None = None

    # --- plumbing --------------------------------------------------------
    def _raw(self, method: str, path: str, body: dict | None = None,
             token: str | None = None) -> dict | list:
        url = f"{self.base}{path}"
        data = json.dumps(body).encode() if body is not None else None
        headers = {"User-Agent": USER_AGENT}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                text = r.read().decode()
        except urllib.error.HTTPError as e:
            detail = e.read().decode()[:400]
            raise SwyftxError(f"{method} {path} -> {e.code}: {detail}") from None
        except Exception as e:
            raise SwyftxError(f"{method} {path} -> {e}") from None
        return json.loads(text) if text.strip() else {}

    def token(self) -> str:
        """A JWT, fetched once per process. Keys are long-lived, tokens a week."""
        if self._token is None:
            res = self._raw("POST", "/auth/refresh/", {"apiKey": self.api_key})
            tok = res.get("accessToken") if isinstance(res, dict) else None
            if not tok:
                raise SwyftxError(f"no accessToken in refresh response: {res}")
            self._token = tok
            print(f"[swyftx] authenticated; scope: {res.get('scope', '?')}")
        return self._token

    def _call(self, method: str, path: str, body: dict | None = None):
        return self._raw(method, path, body, token=self.token())

    # --- reads -----------------------------------------------------------
    def assets(self) -> dict:
        """code -> asset record, including id and minimum_order."""
        if self._assets is None:
            rows = self._raw("GET", "/markets/assets/")
            if not isinstance(rows, list):
                raise SwyftxError(f"unexpected /markets/assets/ shape: {type(rows)}")
            self._assets = {str(r["code"]).upper(): r for r in rows if r.get("code")}
        return self._assets

    def _code_for_id(self, asset_id) -> str | None:
        for code, rec in self.assets().items():
            if str(rec.get("id")) == str(asset_id):
                return code
        return None

    def balances(self) -> dict[str, float]:
        """code -> available balance. Zero balances dropped."""
        rows = self._call("GET", "/user/balance/")
        out: dict[str, float] = {}
        for r in rows if isinstance(rows, list) else []:
            code = self._code_for_id(r.get("assetId"))
            try:
                amount = float(r.get("availableBalance") or 0)
            except (TypeError, ValueError):
                continue
            if code and amount > 0:
                out[code] = amount
        return out

    def rate(self, buy: str, sell: str) -> float | None:
        """Mid price for buy/sell, used only for reporting a position's value."""
        try:
            res = self._call("POST", "/orders/rate/",
                             {"buy": buy.upper(), "sell": sell.upper()})
            return float(res["price"]) if isinstance(res, dict) and "price" in res else None
        except (SwyftxError, KeyError, TypeError, ValueError):
            return None

    def orders(self, limit: int = 20) -> list:
        res = self._call("GET", f"/orders/?limit={limit}&page=1")
        if isinstance(res, dict):
            for key in ("orders", "data", "items"):
                if isinstance(res.get(key), list):
                    return res[key]
            return []
        return res if isinstance(res, list) else []

    # --- the one write ---------------------------------------------------
    def market_order(self, side: str, secondary: str, quantity: float,
                     asset_quantity: str) -> dict:
        """Place a market buy or sell of `secondary` against self.primary.

        side              "buy" or "sell"
        secondary         the crypto, e.g. "BTC"
        quantity          how much
        asset_quantity    which asset `quantity` is denominated in, e.g. "AUD"
                          when spending cash, "BTC" when selling the holding
        """
        if side not in ORDER_TYPES:
            raise SwyftxError(f"side must be buy or sell, got {side!r}")
        body = {
            "primary": self.primary,
            "secondary": secondary.upper(),
            "quantity": f"{quantity:.10f}".rstrip("0").rstrip("."),
            "assetQuantity": asset_quantity.upper(),
            "orderType": ORDER_TYPES[side],
        }
        print(f"[swyftx] POST /orders/ {json.dumps(body)}")
        return self._call("POST", "/orders/", body)


def client() -> SwyftxClient | None:
    """Env-configured client, or None when the strategy is not wired up.

    SWYFTX_API_KEY   the API key from the Swyftx profile page (scopes:
                     app.account.balance + app.orders.create, and app.orders.read
                     if you want probe() to work)
    SWYFTX_LIVE=1    use the LIVE base URL. Absent or anything else -> demo.
    SWYFTX_PRIMARY   cash asset, default AUD
    """
    key = os.environ.get("SWYFTX_API_KEY", "").strip()
    if not key:
        return None
    live = os.environ.get("SWYFTX_LIVE", "").strip() == "1"
    base = LIVE_BASE if live else DEMO_BASE
    print(f"[swyftx] {'LIVE' if live else 'DEMO'} — {base}")
    return SwyftxClient(key, base, env("SWYFTX_PRIMARY", "AUD"))


def probe(cli: SwyftxClient) -> None:
    """Confirm the orderType codes, and how a filled order reports its price,
    from orders Tim has actually placed. READ-ONLY - it places nothing.

    Reads LIVE and DEMO history both, because the test order may have been made
    in either; the same API key is tried against each.

    Prints every field of the most recent order as well as the code, because the
    docs are just as silent on whether `rate` is AUD-per-BTC or BTC-per-AUD, and
    that decides whether the ledger records a $70,000 bitcoin or a $0.0000143 one.
    """
    print("\n[swyftx] order-type probe - current mapping hypothesis:")
    for side, value in ORDER_TYPES.items():
        print(f"    {side:4s} -> {value!r}")

    for label, base in (("LIVE", LIVE_BASE), ("DEMO", DEMO_BASE)):
        c = SwyftxClient(cli.api_key, base, cli.primary)
        print(f"\n[swyftx] --- {label} history ({base}) ---")
        try:
            rows = [r for r in c.orders(limit=25) if isinstance(r, dict)]
        except SwyftxError as e:
            print(f"    could not read ({e})")
            print("    (needs the app.orders.read scope on the key)")
            continue
        if not rows:
            print("    no orders here")
            continue
        for r in rows:
            print(f"    order_type={r.get('order_type', r.get('orderType'))!r:>14}  "
                  f"asset={r.get('secondary_asset', '?')!s:>6}  "
                  f"amount={r.get('amount', '?')!s:>14}  "
                  f"rate={r.get('rate', '?')!s:>14}  status={r.get('status', '?')}")
        print("\n    every field of the most recent order:")
        for k, v in sorted(rows[0].items()):
            print(f"      {k:22s} {v!r}")

    print("\n  Match each code above to what you know that order was (a buy or a")
    print("  sell, at market). If they differ from the hypothesis, set")
    print("  SWYFTX_ORDERTYPE_MARKET_BUY / _MARKET_SELL as repo variables.")


class SwyftxBroker:
    """Swyftx wearing the same shape as AlpacaCryptoBroker, so btctrend/execute.py
    does not care which venue it is talking to.

    THE DEFAULT VENUE (since 2026-12-13). A separate account is separation
    nobody can get wrong; the price is an orderType enum confirmed by probe()
    rather than by documentation.
    """
    name = "swyftx"

    def __init__(self, cli: SwyftxClient):
        self.cli = cli
        self.primary = cli.primary

    def status(self) -> dict:
        bal = self.cli.balances()
        cash = bal.get(self.primary, 0.0)
        return {"crypto_status": "ACTIVE", "enabled": True,
                "cash": cash, "equity": cash,
                "account": f"swyftx:{self.primary}"}

    def holdings(self, assets: list[str]) -> dict[str, float]:
        bal = self.cli.balances()
        return {a.upper(): bal.get(a.upper(), 0.0) for a in assets}

    def cash(self) -> float:
        return self.cli.balances().get(self.primary, 0.0)

    def buy_notional(self, asset: str, usd: float) -> dict:
        # `usd` is really "one slot of the primary currency", which for a Swyftx
        # account is AUD. Named for the interface, not the denomination.
        self._last_spend = usd        # fill() derives the price from this
        return self.cli.market_order("buy", asset, usd, self.primary)

    def sell_qty(self, asset: str, qty: float) -> dict:
        return self.cli.market_order("sell", asset, qty, asset)

    def fill(self, res: dict) -> tuple[float | None, float | None]:
        """(coins, AUD price per coin), or (None, None) if it cannot be told.

        Deliberately does NOT use `rate`: the docs do not say which way round it
        is quoted, and a guess the wrong way records a bitcoin at $0.00001. Price
        is derived from what actually changed hands instead - AUD spent over
        coins received for a buy, `total` over coins for a sell if Swyftx
        reports it. A miss costs the ledger row, never the trade.
        """
        order = res.get("order") if isinstance(res, dict) else None
        if not isinstance(order, dict):
            return None, None
        try:
            coins = float(order.get("amount") or 0)
        except (TypeError, ValueError):
            return None, None
        if coins <= 0:
            return None, None
        spent = getattr(self, "_last_spend", None)
        if spent:
            self._last_spend = None
            return coins, spent / coins
        try:
            total = float(order.get("total") or 0)
        except (TypeError, ValueError):
            total = 0.0
        # A sell's total should be AUD received; only trust it if it lands in
        # AUD territory (more than a dollar a coin).
        if total > 0 and total / coins > 1:
            return coins, total / coins
        return coins, None

def broker() -> SwyftxBroker | None:
    cli = client()
    return SwyftxBroker(cli) if cli is not None else None
