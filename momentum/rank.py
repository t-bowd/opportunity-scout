"""
The ranking rule, pure and testable.

This is the whole strategy. Everything else is plumbing.

    score   return from LOOKBACK days ago to SKIP days ago
    select  highest scores first, at most SECTOR_CAP from any one sector,
            stop at TOP names

The skip is not an optimisation, it is the published convention (Jegadeesh &
Titman's "12-1"): the most recent month tends to REVERSE, so including it means
systematically buying the names that just spiked. The sweep agreed — every
lookback that included the last month ranked worse.

The settings below are the ones that survived the out-of-sample sweep. Every
addition tested made it worse: stops cost 4-9 points a year, and a 200-day
market-regime filter cost 7-10. There is deliberately no stop loss, no profit
target and no time limit here. If you are about to add one, read
run_momentum_sweep.py first.
"""
from __future__ import annotations

from momentum.universe import sector_of

TOP = 5              # concentration is where the edge lives, and the risk
SECTOR_CAP = 3       # free improvement: same return, ~5 points less drawdown
LOOKBACK = 252       # ~12 months of trading days
SKIP = 21            # ~1 month, excluded (short-term reversal)
MIN_HISTORY = LOOKBACK + SKIP + 5


def score(closes: list[float]) -> float | None:
    """Return from LOOKBACK days ago to SKIP days ago, or None if too short.

    None rather than 0.0 on thin history: a zero would rank a name we know
    nothing about above every genuine decliner, which is how an IPO with three
    weeks of data ends up in a 12-month momentum portfolio.
    """
    if len(closes) < MIN_HISTORY:
        return None
    past, recent = closes[-LOOKBACK - 1], closes[-SKIP - 1]
    if past <= 0 or recent <= 0:
        return None
    return recent / past - 1


def rank(prices: dict[str, list[float]]) -> list[tuple[str, float]]:
    """Every scoreable name, best momentum first."""
    scored = [(t, score(c)) for t, c in prices.items()]
    return sorted([(t, s) for t, s in scored if s is not None], key=lambda x: -x[1])


def select(prices: dict[str, list[float]], top: int = TOP,
           sector_cap: int | None = SECTOR_CAP) -> list[tuple[str, float]]:
    """The target portfolio: top `top` by momentum, at most `sector_cap` a sector.

    A name blocked by the cap is SKIPPED, not dropped from consideration — the
    slot passes to the next eligible name down the list, so the portfolio is
    always `top` names when the universe allows it.
    """
    picked: list[tuple[str, float]] = []
    per_sector: dict[str, int] = {}
    for ticker, s in rank(prices):
        sec = sector_of(ticker)
        if sector_cap is not None and per_sector.get(sec, 0) >= sector_cap:
            continue
        picked.append((ticker, s))
        per_sector[sec] = per_sector.get(sec, 0) + 1
        if len(picked) >= top:
            break
    return picked


def plan(target: list[str], held: dict[str, float],
         equity: float) -> dict[str, dict]:
    """What to buy and sell to move from `held` to an equal-weight `target`.

    `held` is ticker -> current market value. Returns ticker -> {action, usd}.

    Names in both are LEFT ALONE unless they have drifted badly. Rebalancing a
    position that is already roughly the right size pays the spread for nothing,
    and at monthly turnover that cost compounds — the sweep charged 15bp a leg
    and it moved the results by several points a year.
    """
    if not target or equity <= 0:
        return {t: {"action": "sell", "usd": v} for t, v in held.items() if v > 0}

    slot = equity / len(target)
    actions: dict[str, dict] = {}
    for ticker, value in held.items():
        if ticker not in target and value > 0:
            actions[ticker] = {"action": "sell", "usd": value}
    for ticker in target:
        value = held.get(ticker, 0.0)
        if value <= 0:
            actions[ticker] = {"action": "buy", "usd": slot}
        elif abs(value - slot) / slot > 0.25:
            # Only correct real drift. A 25% band keeps a winner that has run
            # from being trimmed every month, which is the behaviour the whole
            # strategy depends on.
            delta = slot - value
            actions[ticker] = {"action": "buy" if delta > 0 else "trim",
                               "usd": abs(delta)}
    return actions
