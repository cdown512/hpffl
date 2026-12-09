-- HPFFL Archives — ESPN sync
-- Run once in the Supabase SQL editor, after accounting-migration.sql.
-- Safe to re-run.
--
-- What it does:
--   1. Maps ESPN team ids to franchises (espn_teams).
--   2. Gives ledger_entries and weekly_prizes an external_id, unique, so the
--      nightly sync can re-send everything and never charge anyone twice.
--   3. Adds the detail columns weekly prizes keep (points, ESPN player id).
--   4. Creates accounting_notes if it was never created.
--   5. Removes the hand-entered 2026 acquisition, trade and weekly-prize rows;
--      the first sync run replaces them from ESPN.

begin;

-- ───────────────────────── ESPN team map ─────────────────────────
create table if not exists espn_teams (
  espn_team_id int  primary key,
  franchise_id uuid not null references franchises(id) on delete cascade
);

insert into espn_teams (espn_team_id, franchise_id)
select v.id, franchise_by_alias(v.name)
  from (values
    (1,  'Paranoid Androids'),
    (2,  'Dark Horse'),
    (3,  'Predator'),
    (4,  'Thundercunt'),
    (5,  'Dallas Plowgirls'),
    (6,  'Nytebyrd'),
    (7,  'Bird of Flame'),
    (8,  'War Pigs'),
    (9,  'Eightball'),
    (10, 'Franco''s Fur Coats'),
    (11, 'Trainwreck'),
    (12, 'The Unforgiven'),
    (13, 'Reservoir Dogs'),
    (16, 'Peace Pipes'),
    (17, 'Greatest Show on Paper'),
    (18, 'Grim Outlook')
  ) as v(id, name)
on conflict (espn_team_id) do update set franchise_id = excluded.franchise_id;

do $$
declare n int;
begin
  select count(*) into n from espn_teams where franchise_id is null;
  if n > 0 then raise exception 'espn_teams: % team(s) did not resolve to a franchise', n; end if;
end $$;

-- ───────────────────────── idempotency keys ─────────────────────────
alter table ledger_entries add column if not exists external_id text;
alter table ledger_entries drop constraint if exists ledger_entries_external_id_key;
alter table ledger_entries add constraint ledger_entries_external_id_key unique (external_id);

alter table weekly_prizes
  add column if not exists external_id    text,
  add column if not exists points         numeric(6,2),
  add column if not exists espn_player_id int,
  add column if not exists espn_team_id   int;
alter table weekly_prizes drop constraint if exists weekly_prizes_external_id_key;
alter table weekly_prizes add constraint weekly_prizes_external_id_key unique (external_id);

-- ───────────────────────── commish notes (if missing) ─────────────────────────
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

-- ───────────────────────── read access ─────────────────────────
alter table espn_teams enable row level security;
drop policy if exists "public read" on espn_teams;
create policy "public read" on espn_teams for select to anon, authenticated using (true);
grant select on espn_teams, accounting_notes to anon, authenticated;
-- The sync writes with the service_role key.
grant select on espn_teams, franchises to service_role;
grant select, insert on ledger_entries, weekly_prizes to service_role;

-- ───────────────────────── hand-entered rows the sync replaces ─────────────────────────
delete from ledger_entries
 where year = 2026 and source = 'sheet-2026'
   and kind in ('acq_fee', 'trade_fee', 'weekly_prize');

commit;

-- Tell the Data API about the new table and columns right away.
notify pgrst, 'reload schema';

-- Check: 16 rows, every one with a franchise.
select e.espn_team_id, f.name
  from espn_teams e join franchises f on f.id = e.franchise_id
 order by e.espn_team_id;
