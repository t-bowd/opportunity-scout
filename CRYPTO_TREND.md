# Crypto trend book

A third, separate strategy: hold an asset while it is trending above its own
100-day average, sit in cash when it is not.

## The rule

```
avg  = mean of the last 100 COMPLETED daily closes (USD)
buy    if last close >  avg * 1.03   and we are in cash
sell   if last close <  avg * 0.97   and we are holding
else   do nothing
```

Checked daily. No stop loss, no profit target, no time limit — the average *is*
the exit, just a slow one. A hard stop would eject on noise, which is the lesson
the signal book paid for.

## What it is for

**It cuts drawdown. It does not reliably raise return.** That distinction is the
whole point and it is not a hedge.

Across twelve coins back to 2017, the rule reduced the worst drawdown on
**12 of 12** but improved return on only **7 of 12**. The published literature
agrees: [Le & Ruthbah](https://www.monash.edu/__data/assets/pdf_file/0011/3744821/Trend-following-Strategies-for-Crypto-Investors.pdf)
and independent [train/test work](https://github.com/whoistorres/btc-ma-backtest)
both find the apparent return edge shrinks out of sample while the drawdown
benefit holds. The money comes from the asset rising; this only decides whether
to be aboard.

Bitcoin, out of sample (Oct 2020 → Dec 2026), 0.20%/side:

| | CAGR | worst drawdown |
|---|---|---|
| buy & hold | +16.6% | −76.6% |
| 100-day trend | +14.2% | −45.8% |

## Why these parameters

**100-day lookback.** 50 scored best out of sample, 200 best in sample — the
signature of a parameter the data cannot resolve. 100 sits between them and won
neither half.

**3% buffer.** A bare crossover trades every time price brushes the average:
6.1 round trips a year on BTC, including clusters of 1-day round trips worth ~0%
that exist only to pay fees (February 2025 produced four in ten days). The 2–5%
region beat no buffer on *every* window tested, so "a buffer helps" is robust;
3% is taken because it trades least, a reason that does not depend on having
seen the test set.

**Daily, not weekly.** Weekly checking was the other candidate damper and it was
clearly worse — it cut trades but cost ~15 points of CAGR and *widened* the
drawdown to −76%, because a trend that breaks on Tuesday gets ridden for another
six days.

## What it feels like

Over 12 years: 74 round trips, **41% of them profitable.** Eight trades gained
more than +50% (the best, through 2020–21, +394%) and those eight carry the
entire result. The rest are mostly small losses.

You will be wrong most of the time, in small amounts, waiting for the two or
three big trends that pay for all of it. The failure mode is not the maths — it
is switching the thing off during the boring losing stretch, which is when it is
doing its job.

## Separation from the other books

**Stocks live in Alpaca. Crypto lives in Swyftx. Separate accounts, separate
money, and neither job holds the other's keys.**

| | momentum | **crypto trend** |
|---|---|---|
| account | Alpaca | **Swyftx** |
| workflow | `momentum-rebalance.yml` | **`btc-trend.yml`** |
| keys it can see | Alpaca only | **Swyftx only** |
| ledger tag | `'momentum'` | **`'btc_trend'`** |
| money | whatever is in Alpaca | **whatever is in Swyftx** |

To fund the crypto book, deposit into Swyftx. To fund momentum, deposit into
Alpaca. Nothing has to be configured or kept in sync, and a smoke check fails if
either workflow ever gains the other's keys.

**Why not one Alpaca account?** It was tried (Alpaca does have crypto enabled)
and backed out on 2026-12-13. Keeping two strategies' money apart inside one
account needs a running ledger of each one's capital. The fixed cash reserve
that stood in for one could not follow money that grows and shrinks — and once
bitcoin was held, its value was subtracted from momentum twice. A separate
account is separation nobody can get wrong.

## Setup

1. Run `db/migrations/009_btc_trend_strategy.sql` in the Supabase SQL editor.
2. In Swyftx: Profile → API Keys → create a key with **`app.account.balance`,
   `app.orders.create`, `app.orders.read`** — nothing else, and never a
   withdrawal scope.
3. Add it to the repo as secret **`SWYFTX_API_KEY`**. Leave `SWYFTX_LIVE` unset:
   the job then talks to Swyftx's demo API and moves nothing real.
4. **Confirm the order codes** (below).
5. Deposit what you want this book to have into Swyftx, then set secret
   `SWYFTX_LIVE` to `1`.

Optional repo variables: `BTCTREND_ASSETS` (default `BTC`; `BTC,ETH` is the other
defensible setting) and `BTCTREND_MAX_AUD` to cap a slot below the balance.

## ⚠️ Confirming the order codes

**Swyftx does not publish its `orderType` codes.** The schema says "number or
number or string" and no page lists the market-order values. A wrong value does
not error — it places a different *valid* order, possibly the opposite side. It
is equally silent on whether `rate` is AUD-per-coin or coin-per-AUD, so the
ledger never uses `rate`; price comes from what actually changed hands.

To settle it from real data:

1. In the Swyftx app, make one tiny market **buy** and one tiny market **sell**
   (demo mode if the app offers it, otherwise ~$10 live).
2. Run the probe — read-only, it places nothing:

```bash
gh workflow run btc-trend.yml -f probe=true
```

It reads both live and demo history and prints each order's code plus every
field of the latest one. If the codes differ from `MARKET_BUY` / `MARKET_SELL`,
set repo variables `SWYFTX_ORDERTYPE_MARKET_BUY` / `_MARKET_SELL`.

## Current state

As of 2026-12-10 the rule says **cash**. BTC is ~$50,420 against a 100-day
average of ~$74,332 — 32% below the band, needing roughly +52% to signal a buy.

It exited on 2026-11-06 at $75,747. Price has since fallen to ~$50,420, so the
rule sidestepped about a third of the asset's value in real time. That is one
observation, not proof — but it is the behaviour the model exists for, and it
means the book starts in cash rather than buying into a downtrend.
