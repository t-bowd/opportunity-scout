"""
Mirror the momentum book into Supabase.

The broker is the source of truth for what we hold — momentum rests no orders and
carries no per-position state, so there is nothing the database has to remember in
order to run. This mirror exists for the RECORD: so the realised ledger, the
snapshot and the graduation review can see the momentum book beside the signal
book on the same terms.

That means a write failure here must never stop a trade or leave the broker and
the book disagreeing about whether an order happened. Every function fails soft
and says so loudly; a missing row is a hole in the record, which is recoverable,
while a blocked sell is money.

Rows are tagged strategy='momentum' (migration 008). Fills are recorded at the
price and quantity the BROKER reports, never at the price we intended — a notional
order fills in fractions at whatever the market gave us.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from db.client import get_client, insert_paper_position, close_paper_position


def _week_of(d: date) -> str:
    return (d - __import__("datetime").timedelta(days=d.weekday())).isoformat()


def open_rows() -> dict[str, dict]:
    """Open momentum rows, keyed by ticker. {} on any failure (fail soft)."""
    try:
        rows = (get_client().table("paper_positions")
                .select("*").eq("strategy", "momentum").eq("status", "open")
                .execute().data) or []
        return {r["ticker"]: r for r in rows}
    except Exception as e:
        print(f"[momentum/store] read failed (soft): {e}")
        return {}


def record_entry(ticker: str, qty: float, fill_usd: float, fx_rate: float,
                 score: float | None = None) -> None:
    today = date.today()
    try:
        insert_paper_position({
            "ticker": ticker,
            "market": "US",
            "strategy": "momentum",
            "pattern": "momentum",
            "broker": "alpaca",
            "entry_price_usd": round(fill_usd, 4),
            "entry_price_aud": round(fill_usd / fx_rate, 4) if fx_rate else None,
            "quantity": round(qty, 8),
            "brokerage_aud": 0,          # Alpaca US equities are commission-free
            "entry_date": today.isoformat(),
            "entry_week_of": _week_of(today),
            # The 12-1 momentum at entry, stored where score_at_entry lives, so a
            # later analysis can ask whether buying a +240% name beats a +90% one
            # without needing a new column.
            "score_at_entry": int(round(score * 100)) if score is not None else None,
            "status": "open",
        })
        print(f"[momentum/store] recorded ENTRY {ticker} {qty:.6f} @ ${fill_usd:.2f}")
    except Exception as e:
        print(f"[momentum/store] entry record FAILED for {ticker} (soft): {e} "
              f"— the TRADE went through, only the record is missing")


def record_exit(ticker: str, fill_usd: float, fx_rate: float) -> None:
    """Close the open momentum row for `ticker` at the broker's fill."""
    row = open_rows().get(ticker)
    if row is None:
        print(f"[momentum/store] no open row for {ticker} — nothing to close")
        return
    try:
        entry_aud = float(row["entry_price_aud"])
        qty = float(row["quantity"])
        exit_aud = fill_usd / fx_rate if fx_rate else entry_aud
        pnl_aud = (exit_aud - entry_aud) * qty
        close_paper_position(row["id"], {
            # Not 'closed_stop' and not 'closed_time': it fell out of the top 5,
            # which is its own thing and must not pollute the exit analysis.
            "status": "closed_rank",
            "exit_reason": "rank_exit",
            "exit_price_usd": round(fill_usd, 4),
            "exit_price_aud": round(exit_aud, 4),
            "exit_date": date.today().isoformat(),
            "pnl_aud": round(pnl_aud, 2),
            "pnl_pct": round((exit_aud / entry_aud - 1) * 100, 2) if entry_aud else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        print(f"[momentum/store] recorded EXIT {ticker} @ ${fill_usd:.2f} "
              f"({pnl_aud:+.2f} AUD)")
    except Exception as e:
        print(f"[momentum/store] exit record FAILED for {ticker} (soft): {e} "
              f"— the TRADE went through, only the record is missing")
