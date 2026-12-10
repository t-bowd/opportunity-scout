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
| broker | Alpaca | Alpaca | **Alpaca** (crypto) |
| workflow | `daily.yml` | `momentum-rebalance.yml` | **`btc-trend.yml`** |
| ledger tag | `strategy='signal'` | `'momentum'` | **`'btc_trend'`** |
| capital | its own | its own | **`BTCTREND_MAX_USD`** |

Alpaca turned out to have crypto enabled on the account, so this book runs there
rather than on Swyftx. That is the better venue — the client is the one already
carrying the equity book, the order schema is published, and it settles in USD,
which is the currency the rule was tested in.

**The cost is that separation is no longer physical.** Two strategies now share
one account, so it rests on two guards, both smoke-checked:

1. **`broker_state()` filters to the momentum universe** and excludes foreign
   positions from the equity it sizes against. The monthly rebalance sells every
   holding outside its target, so without this, crypto would be liquidated on
   the 1st of the month. Momentum may sell only what momentum could have bought.
2. **`BTCTREND_RESERVE_USD` holds cash back from momentum.** This book is in
   cash most of the time by design, and cash is indistinguishable from
   unallocated capital — so without a reserve momentum absorbs the sleeve into
   equities and there is nothing to buy with when the trend signal finally
   fires.

`BTCTREND_BROKER=swyftx` restores hard separation if you ever want it, at the
cost of the unverified enum below and a currency mismatch against the signal.

## Setup

1. Run `db/migrations/009_btc_trend_strategy.sql` in the Supabase SQL editor.
2. Set repo variable **`BTCTREND_MAX_USD`** to what this book may spend. Nothing
   else is needed — it uses the Alpaca keys the momentum book already has.
3. Set **`BTCTREND_RESERVE_USD`** to the same figure, so the monthly momentum
   rebalance stops counting that cash as its own.
4. Let a few daily runs go by and read the emails before changing anything.

Confirmed on the account (2026-12-11): `crypto_status` **ACTIVE**, tier 1, 73
tradable pairs, all fractional. `BTC/USD` minimum order is 0.000020427 — about a
dollar — so a four-figure account is not a constraint here the way whole shares
were for the equity book.

Optional: `BTCTREND_ASSETS` (default `BTC`; `BTC,ETH` is the other defensible
setting), `BTCTREND_BROKER` (`alpaca` default, `swyftx` alternative).

### Alpaca crypto specifics this handles

Crypto `time_in_force` must be `gtc` or `ioc` — the `day` the equity book uses
is rejected outright. And `/v2/orders` takes `BTC/USD` while `/v2/positions`
reports the same holding as `BTCUSD`; treating those as different assets would
make the book see no position and buy again every single day, so both forms
normalise to `BTC` and a smoke check pins it.

## ⚠️ Unverified, and only if you choose Swyftx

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

**On Alpaca this problem does not exist** — the order schema is published and
`--probe` says so and exits. That is the main reason Alpaca is the default.

## Current state

As of 2026-12-10 the rule says **cash**. BTC is ~$50,420 against a 100-day
average of ~$74,332 — 32% below the band, needing roughly +52% to signal a buy.

It exited on 2026-11-06 at $75,747. Price has since fallen to ~$50,420, so the
rule sidestepped about a third of the asset's value in real time. That is one
observation, not proof — but it is the behaviour the model exists for, and it
means the book starts in cash rather than buying into a downtrend.
