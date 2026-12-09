-- HPFFL Archives — sync status. Run once in the Supabase SQL editor. Safe to re-run.
-- The ESPN sync job records the time of every real run (scheduled or manual,
-- not dry runs) here; the Accounting page shows it as "Last updated".

create table if not exists sync_status (
  job         text primary key,          -- 'espn-sync'
  last_run_at timestamptz not null,
  trigger     text                       -- 'schedule' | 'workflow_dispatch' | 'manual'
);

alter table sync_status enable row level security;
drop policy if exists "public read" on sync_status;
create policy "public read" on sync_status for select to anon, authenticated using (true);
grant select on sync_status to anon, authenticated;
grant select, insert, update on sync_status to service_role;

notify pgrst, 'reload schema';
