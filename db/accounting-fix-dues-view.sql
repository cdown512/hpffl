-- Replaces v_dues_status so a carried-in credit counts toward dues owed.
-- Run this on its own; it is also folded into accounting-migration.sql.

-- Dues collection status for a season. A franchise carrying credit from last
-- season owes less at the draft, so the carryover is part of the calculation --
-- this mirrors the sheet's "$ DUE BY DRAFT" and "STARTING BALANCE" columns.
drop view if exists v_dues_status;
create view v_dues_status as
  select s.year, s.franchise_id, s.franchise,
         s.dues                                        as dues_charged,
         s.paid                                        as paid,
         round(s.carryover + s.dues, 2)                as due_by_draft,
         round(s.carryover + s.dues - s.paid, 2)       as starting_balance,
         round(greatest(s.carryover + s.dues - s.paid, 0), 2) as still_due,
         case when s.dues = 0                            then 'exempt'
              when s.carryover + s.dues - s.paid <= 0    then 'settled'
              when s.paid > 0                            then 'partial'
              else 'unpaid' end                        as status
    from v_accounting_season s;

alter view v_dues_status set (security_invoker = on);

-- Check: every 2026 franchise should read 'settled' or 'exempt'.
select franchise, dues_charged, paid, due_by_draft, starting_balance, status
  from v_dues_status where year = 2026 order by status, franchise;
