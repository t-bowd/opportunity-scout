"""
The decision rule. Pure functions, no network, no broker — so the thing that
decides whether to hold real money is the thing the smoke test exercises.

THE RULE
  avg   = mean of the last 100 COMPLETED daily closes
  in    if last close >  avg * 1.03
  out   if last close <  avg * 0.97
  else    keep whatever is already held

WHY A BUFFER AND NOT A BARE CROSSOVER
A bare crossover trades every time price brushes the average. Backtested on BTC
to 2014 that is 6.1 round trips a year, and clusters of them are 1-day round
trips worth ~0% that exist only to pay fees (February 2025 produced four in ten
days). A 3% band cut that to 2.3 trips a year AND improved every measure:

                       CAGR    maxDD   Calmar   trips/yr
  no buffer          +59.6%   -64.5%     0.92        6.1
  1% buffer          +61.4%   -64.6%     0.95        3.7
  2% buffer          +65.9%   -62.9%     1.05        2.7
  3% buffer          +68.4%   -63.0%     1.08        2.3   <-- chosen
  5% buffer          +63.4%   -64.9%     0.98        1.9

The 2-5% region beats no buffer on every window tested (full, first half, second
half), so "a buffer helps" is robust. Choosing 3% inside that region is close to
arbitrary — it wins on the out-of-sample half, but 2% and 3% are a dead heat in
sample (+91.6% vs +91.5%), so treat the difference as noise. 3% is taken because
it trades the least of the good ones, which is a reason that does not depend on
having seen the test set.

WHY DAILY AND NOT WEEKLY
Checking weekly was the other candidate damper and it was clearly WORSE — it cut
trades but cost ~15 points of CAGR and WIDENED the drawdown (-76% vs -63%),
because a trend that breaks on a Tuesday is ridden for another six days. The
frequent look is doing real work; the buffer is what should absorb the noise.

LOOKBACK
100 days, not 50 or 200. 50 scored best out of sample and 200 best in sample,
which is the signature of a parameter the data cannot resolve; 100 sits between
them and was not the winner of either half.
"""
from __future__ import annotations

MA_DAYS = 100
BUFFER = 0.03
MIN_CLOSES = MA_DAYS + 1      # need a full window plus one to compare

IN, OUT = "in", "out"


def average(closes: list[float], ma_days: int = MA_DAYS) -> float | None:
    """Mean of the last `ma_days` completed closes, or None if short."""
    if len(closes) < ma_days:
        return None
    window = closes[-ma_days:]
    return sum(window) / len(window)


def target_state(closes: list[float], current: str,
                 ma_days: int = MA_DAYS, buffer: float = BUFFER) -> str:
    """Where we WANT to be: IN, OUT, or whatever `current` is inside the band.

    `closes` must be COMPLETED daily closes, oldest first, and must NOT include
    today's partial bar — the backtest decided on data strictly before the bar it
    acted on, and including a live intraday price here would make the live rule a
    different rule from the tested one.
    """
    avg = average(closes, ma_days)
    if avg is None or avg <= 0:
        return current            # not enough history to have an opinion
    last = closes[-1]
    if last > avg * (1 + buffer):
        return IN
    if last < avg * (1 - buffer):
        return OUT
    return current                # inside the dead band: do nothing


def decide(closes: list[float], holding: bool,
           ma_days: int = MA_DAYS, buffer: float = BUFFER) -> str:
    """"buy", "sell" or "hold"."""
    want = target_state(closes, IN if holding else OUT, ma_days, buffer)
    if want == IN and not holding:
        return "buy"
    if want == OUT and holding:
        return "sell"
    return "hold"


def describe(closes: list[float], holding: bool,
             ma_days: int = MA_DAYS, buffer: float = BUFFER) -> dict:
    """Everything a human or an email needs to see why the answer is the answer."""
    avg = average(closes, ma_days)
    if avg is None:
        return {"ready": False, "closes": len(closes), "need": ma_days}
    last = closes[-1]
    upper, lower = avg * (1 + buffer), avg * (1 - buffer)
    if last > upper:
        zone = "above the band"
    elif last < lower:
        zone = "below the band"
    else:
        zone = "inside the band (no trade)"
    return {
        "ready": True, "last": last, "avg": avg,
        "upper": upper, "lower": lower, "zone": zone,
        "pct_vs_avg": last / avg - 1,
        # How far price must move to flip the decision. A reader can tell at a
        # glance whether a trade is imminent or weeks away.
        "to_buy_pct": (upper / last - 1) if not holding else None,
        "to_sell_pct": (lower / last - 1) if holding else None,
        "action": decide(closes, holding, ma_days, buffer),
    }
