"""
Trend-gated crypto holding — a SEPARATE strategy from the momentum book.

Deliberately walled off from `momentum/` and `paper_trader/`: its own broker, its
own capital, its own workflow, its own `strategy` tag in the ledger. Nothing here
imports the momentum book and nothing there imports this. The one place they
could have collided is the momentum rebalance, which sells every broker holding
that is not in its target — see the guard in momentum/rank.py.

WHAT IT IS
  Hold the asset while it is above its own 100-day average, sit in cash when it
  is below, with a 3% buffer either side so a price resting on the average does
  not generate a trade a week.

WHAT IT IS NOT
  A profit engine. Across twelve coins the rule cut the worst drawdown on 12/12,
  but improved return on only 7/12 — the drawdown benefit is the robust part and
  the return benefit is close to a coin flip. The money comes from the asset
  rising; this only decides whether to be aboard. See CRYPTO_TREND.md.
"""
