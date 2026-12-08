-- Commish notes: one free-text note per franchise per season, shown on the
-- Accounting page's Off-season tab (click to open). Edit rows in the Supabase
-- table editor.
create table if not exists accounting_notes (
  year         int  not null references league_seasons(year) on delete cascade,
  franchise_id uuid not null references franchises(id) on delete cascade,
  note         text not null,
  updated_at   timestamptz not null default now(),
  primary key (year, franchise_id)
);

alter table accounting_notes enable row level security;
drop policy if exists "accounting_notes read" on accounting_notes;
create policy "accounting_notes read" on accounting_notes for select using (true);
grant select on accounting_notes to anon, authenticated;
