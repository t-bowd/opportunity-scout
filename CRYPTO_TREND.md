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

| | signal | momentum | **crypto trend** |
|---|---|---|---|
| broker | Alpaca | Alpaca | **Swyftx** |
| workflow | `daily.yml` | `momentum-rebalance.yml` | **`btc-trend.yml`** |
| ledger tag | `strategy='signal'` | `'momentum'` | **`'btc_trend'`** |
| capital | its own | its own | **`BTCTREND_MAX_AUD`** |

The one place they could have collided: the momentum rebalance sells every
broker holding outside its target. `run_momentum_rebalance.broker_state()` now
filters holdings to the momentum universe and excludes foreign positions from
the equity it sizes against, so momentum can only sell what momentum could have
bought. There is a smoke check pinning that.

## Setup

1. Run `db/migrations/009_btc_trend_strategy.sql` in the Supabase SQL editor.
2. Create a Swyftx API key (profile → API Keys) with scopes
   `app.account.balance`, `app.orders.create`, `app.orders.read`.
3. Add repo secret `SWYFTX_API_KEY`. **Leave `SWYFTX_LIVE` unset** — the client
   defaults to `api.demo.swyftx.com.au` and places nothing real.
4. Confirm the order-type codes (below), place a demo buy and a demo sell, check
   they round trip.
5. Only then set `SWYFTX_LIVE=1`, and start small.

Optional repo variables: `BTCTREND_ASSETS` (default `BTC`; `BTC,ETH` is the
other defensible setting), `BTCTREND_MAX_AUD`, `SWYFTX_PRIMARY` (default `AUD`).

## ⚠️ The one unverified thing

**Swyftx does not publish its `orderType` codes.** The request schema types the
field as "number or number or string" and the single worked example sends `"1"`
beside a limit trigger; the prose names `LIMIT_BUY` / `LIMIT_SELL` etc., but no
page lists the market-order values.

Getting this wrong does not fail loudly — it places a different *valid* order,
possibly on the opposite side. So the values live in `ORDER_TYPES` in
`btctrend/swyftx.py`, overridable by `SWYFTX_ORDERTYPE_MARKET_BUY` /
`_MARKET_SELL`, and:

```bash
python run_btc_trend.py --probe
```

reads your own Swyftx order history and prints the `order_type` each past order
actually used. Treat the defaults as a hypothesis until that agrees.

## Current state

As of 2026-12-10 the rule says **cash**. BTC is ~$50,420 against a 100-day
average of ~$74,332 — 32% below the band, needing roughly +52% to signal a buy.

It exited on 2026-11-06 at $75,747. Price has since fallen to ~$50,420, so the
rule sidestepped about a third of the asset's value in real time. That is one
observation, not proof — but it is the behaviour the model exists for, and it
means the book starts in cash rather than buying into a downtrend.
