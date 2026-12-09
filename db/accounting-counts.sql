-- HPFFL Archives — counts for the In-season columns
-- Run once in the Supabase SQL editor, after espn-sync.sql. Safe to re-run.
--
-- Adds three columns to the end of v_accounting_season:
--   trade_count   trades charged (one per team per processed trade)
--   acq_count     players added and charged
--   weekly_count  weekly prizes won; a prize split two ways counts 0.5
-- They count only the ESPN-synced detail, so seasons entered as totals (and
-- older archived seasons) come back null and the page shows dollars alone.

create or replace view v_accounting_season with (security_invoker = on) as
  select l.year,
         l.franchise_id,
         f.name as franchise,
         coalesce(sum(l.amount) filter (where l.kind = 'carryover'), 0)          as carryover,
         coalesce(sum(l.amount) filter (where l.kind = 'dues'), 0)               as dues,
         coalesce(-sum(l.amount) filter (where l.kind = 'payment'), 0)           as paid,
         coalesce(sum(l.amount) filter (where l.kind = 'acq_fee'), 0)            as acq_fees,
         coalesce(sum(l.amount) filter (where l.kind = 'trade_fee'), 0)          as trade_fees,
         coalesce(-sum(l.amount) filter (where l.kind = 'weekly_prize'), 0)      as weekly_prizes,
         coalesce(-sum(l.amount) filter (where l.kind = 'playoff_prize'), 0)     as playoff_prizes,
         coalesce(sum(l.amount) filter (where l.kind = 'side_game_entry'), 0)    as side_game_entries,
         coalesce(-sum(l.amount) filter (where l.kind = 'side_game_winnings'), 0) as side_game_winnings,
         coalesce(sum(l.amount) filter (where l.kind = 'winnings_paid'), 0)      as winnings_paid,
         coalesce(sum(l.amount) filter (where l.kind in ('adjustment','other')), 0) as adjustments,
         sum(l.amount)                                                          as net,
         -- new: counts, from the ESPN-synced detail only
         case when bool_or(l.source = 'espn-sync')
              then count(*) filter (where l.kind = 'trade_fee' and l.source = 'espn-sync') end as trade_count,
         case when bool_or(l.source = 'espn-sync')
              then count(*) filter (where l.kind = 'acq_fee' and l.source = 'espn-sync') end   as acq_count,
         (select sum(w.share) from weekly_prizes w
           where w.year = l.year and w.franchise_id = l.franchise_id)          as weekly_count
    from ledger_entries l
    join franchises f on f.id = l.franchise_id
   group by l.year, l.franchise_id, f.name;

notify pgrst, 'reload schema';

-- Check: 2026 counts per team.
select franchise, trade_fees, trade_count, acq_fees, acq_count, weekly_prizes, weekly_count
  from v_accounting_season where year = 2026 order by franchise;
