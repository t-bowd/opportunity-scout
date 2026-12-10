"""
Mirror the crypto trend book into Supabase.

Same contract as momentum/store.py: the BROKER is the source of truth for what we
hold, this is for the record, and every function FAILS SOFT. A hole in the ledger
is recoverable; a blocked sell is money.

Rows are tagged strategy='btc_trend', market='CRYPTO', status closes as
'closed_trend' (migration 009). The tag is what keeps this book out of the signal
book's expectancy and the momentum book's — blending them hid a live 0-for-6
record once already.

Priced in AUD, because the Swyftx account trades against AUD. The USD leg is a
conversion for comparability and is left NULL if no FX rate is available.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from db.client import get_client, insert_paper_position, close_paper_position

STRATEGY = "btc_trend"


def _week_of(d: date) -> str:
    return (d - timedelta(days=d.weekday())).isoformat()


def open_rows() -> dict[str, dict]:
    """Open trend rows keyed by asset code. {} on any failure (fail soft)."""
    try:
        rows = (get_client().table("paper_positions")
                .select("*").eq("strategy", STRATEGY).eq("status", "open")
                .execute().data) or []
        return {r["ticker"]: r for r in rows}
    except Exception as e:
        print(f"[btctrend/store] read failed (soft): {e}")
        return {}


def record_entry(asset: str, qty: float, price_aud: float,
                 fx_rate: float | None = None) -> None:
    today = date.today()
    try:
        insert_paper_position({
            "ticker": asset,
            "market": "CRYPTO",
            "strategy": STRATEGY,
            "pattern": "trend_100d",
            "broker": "swyftx",
            "entry_price_aud": round(price_aud, 4),
            "entry_price_usd": round(price_aud * fx_rate, 4) if fx_rate else None,
            "quantity": round(qty, 8),
            # Swyftx charges a spread rather than a line-item commission, so there
            # is no brokerage figure to record; the cost is already inside the fill.
            "brokerage_aud": 0,
            "entry_date": today.isoformat(),
            "entry_week_of": _week_of(today),
            "score_at_entry": None,       # no score in this strategy
            "status": "open",
        })
        print(f"[btctrend/store] recorded ENTRY {asset} {qty:.8f} @ ${price_aud:,.2f} AUD")
    except Exception as e:
        print(f"[btctrend/store] entry record FAILED for {asset} (soft): {e} "
              f"— the TRADE went through, only the record is missing")


def record_exit(asset: str, price_aud: float, fx_rate: float | None = None) -> None:
    row = open_rows().get(asset)
    if row is None:
        print(f"[btctrend/store] no open row for {asset} — nothing to close")
        return
    try:
        entry_aud = float(row["entry_price_aud"])
        qty = float(row["quantity"])
        pnl_aud = (price_aud - entry_aud) * qty
        close_paper_position(row["id"], {
            "status": "closed_trend",
            "exit_reason": "trend_exit",
            "exit_price_aud": round(price_aud, 4),
            "exit_price_usd": round(price_aud * fx_rate, 4) if fx_rate else None,
            "exit_date": date.today().isoformat(),
            "pnl_aud": round(pnl_aud, 2),
            "pnl_pct": round((price_aud / entry_aud - 1) * 100, 2) if entry_aud else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        print(f"[btctrend/store] recorded EXIT {asset} @ ${price_aud:,.2f} AUD "
              f"({pnl_aud:+,.2f} AUD)")
    except Exception as e:
        print(f"[btctrend/store] exit record FAILED for {asset} (soft): {e} "
              f"— the TRADE went through, only the record is missing")
