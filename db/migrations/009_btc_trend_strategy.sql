-- Migration 009: let paper_positions hold the crypto trend book.
-- Run in the Supabase SQL editor before the first btctrend run that records a fill.
--
-- The trade does NOT depend on this: btctrend/store.py fails soft, so a missing
-- migration costs you the record, not the order. Run it anyway — the whole point
-- of the mirror is that the ledger can show this book beside the others.
--
-- ⚠️ EVERY CHECK BELOW IS REBUILT FROM THE CURRENT CONSTRAINT, NOT FROM 002.
-- Migration 008's first version rebuilt the status list from the original table
-- definition and silently dropped 'closed_trail' (added by 003), which Postgres
-- refused with "check constraint ... is violated by some row". The lists here
-- carry forward everything 002, 003 and 008 established and only ADD to it.

-- 1. A third strategy. 008 allowed ('signal', 'momentum'); both are carried.
ALTER TABLE paper_positions
  DROP CONSTRAINT IF EXISTS paper_positions_strategy_check;
ALTER TABLE paper_positions
  ADD CONSTRAINT paper_positions_strategy_check
  CHECK (strategy IN ('signal', 'momentum', 'btc_trend'));

-- 2. Crypto is neither US nor ASX. 002 allowed ('US', 'ASX'); both are carried.
ALTER TABLE paper_positions
  DROP CONSTRAINT IF EXISTS paper_positions_market_check;
ALTER TABLE paper_positions
  ADD CONSTRAINT paper_positions_market_check
  CHECK (market IN ('US', 'ASX', 'CRYPTO'));

-- 3. A trend exit is not a stop, not a time limit and not a rank change: price
--    closed below the 100-day average by more than the buffer. Recording it as
--    its own reason keeps it out of the exit analysis that reads the signal
--    book's stop and time-exit behaviour.
--    Carries 'closed_time'/'closed_stop'/'closed_manual' (002),
--    'closed_trail' (003) and 'closed_rank' (008).
ALTER TABLE paper_positions
  DROP CONSTRAINT IF EXISTS paper_positions_status_check;
ALTER TABLE paper_positions
  ADD CONSTRAINT paper_positions_status_check
  CHECK (status IN ('open', 'closed_time', 'closed_stop', 'closed_trail',
                    'closed_manual', 'closed_rank', 'closed_trend'));

-- 4. This book is priced in AUD at a Swyftx account, so the USD leg is a
--    conversion rather than the traded price. It is still filled in when an FX
--    rate is available, but a failed FX lookup must not cost us the whole row —
--    P&L everywhere reads entry_price_aud.
ALTER TABLE paper_positions
  ALTER COLUMN entry_price_usd DROP NOT NULL;
