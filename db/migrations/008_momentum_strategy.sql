-- Migration 008: let paper_positions hold the momentum book alongside the signal book.
-- Run in the Supabase SQL editor before the first live momentum rebalance.

-- 1. Which strategy opened the row. Everything already in the table came from the
--    signal pipeline, so the default backfills the history correctly and the
--    graduation review, snapshot and analysis keep describing the same sample
--    they always did.
ALTER TABLE paper_positions
  ADD COLUMN IF NOT EXISTS strategy TEXT NOT NULL DEFAULT 'signal'
  CHECK (strategy IN ('signal', 'momentum'));

-- 2. Fractional shares. The signal book bought whole shares because a resting
--    stop cannot be attached to a fractional Alpaca order; momentum rests nothing
--    and uses notional orders, which fill in fractions. An INT column would
--    silently round 12.47 shares to 12 and the stored book would stop matching
--    the broker — the exact class of drift that cost us twice this month.
ALTER TABLE paper_positions
  ALTER COLUMN quantity TYPE NUMERIC(16, 8);

-- 3. The momentum book has no opportunity behind it and no Gemini score, so the
--    two NOT NULLs that assume one have to go. Existing rows are untouched.
ALTER TABLE paper_positions
  ALTER COLUMN score_at_entry DROP NOT NULL;
ALTER TABLE paper_positions
  ALTER COLUMN pattern DROP NOT NULL;

-- 4. Momentum exits are neither a stop nor a time limit — a name simply fell out
--    of the top 5. 'closed_rank' records that honestly rather than mislabelling it
--    as something the exit analysis would then misread.
--
--    MUST carry 'closed_trail' through. Migration 003 added it for trailing-stop
--    closes and the table holds such rows; the first version of this migration
--    rebuilt the list from 002 and dropped it, which Postgres correctly refused
--    with "check constraint ... is violated by some row". When replacing a CHECK,
--    start from the CURRENT constraint, not from the table's original definition.
ALTER TABLE paper_positions
  DROP CONSTRAINT IF EXISTS paper_positions_status_check;
ALTER TABLE paper_positions
  ADD CONSTRAINT paper_positions_status_check
  CHECK (status IN ('open', 'closed_time', 'closed_stop', 'closed_trail',
                    'closed_manual', 'closed_rank'));

CREATE INDEX IF NOT EXISTS idx_paper_positions_strategy
  ON paper_positions (strategy, status);
