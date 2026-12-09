-- HPFFL Archives — game results and Team MVPs
-- Run once in the Supabase SQL editor, before seed-game-results-2003-2013.sql.
-- Safe to re-run.
--
-- matchups (already in schema.sql, unused until now) holds every game:
--   regular season: kind = 'regular', week = 1..N
--   postseason:     kind = 'playoff', week = null, with round / conference
-- home_* / away_* are "Team 1" / "Team 2" from the sheets; HPFFL games have no
-- home field, so the order carries no meaning. Ties are allowed.
--
-- team_mvps holds each franchise's highest-scoring player for a regular season.
--
-- Both carry source + external_id so the ESPN sync can add each new season's
-- games and MVPs alongside the sheet history without duplicating anything.

begin;

-- ───────────────────────── games ─────────────────────────
alter table matchups
  add column if not exists round       text,     -- 'wild_card' | 'conference' | 'championship' | bowl name
  add column if not exists round_order int,      -- 1 = wild card, 2 = conference, 3 = championship
  add column if not exists conference  text,     -- 'FFC' | 'IFC' for conference-level playoff games
  add column if not exists label       text,     -- as written in the source, e.g. 'IFC Wild Card 2'
  add column if not exists source      text,     -- 'sheet' | 'espn-sync'
  add column if not exists external_id text;

alter table matchups drop constraint if exists matchups_round_check;
alter table matchups add constraint matchups_round_check
  check (round is null or round in ('wild_card','conference','championship','miss_lilly_bowl','chihuahua_bowl'));
alter table matchups drop constraint if exists matchups_conference_check;
alter table matchups add constraint matchups_conference_check
  check (conference is null or conference in ('FFC','IFC'));
alter table matchups drop constraint if exists matchups_external_id_key;
alter table matchups add constraint matchups_external_id_key unique (external_id);

-- Playoff games have no week number.
alter table matchups alter column week drop not null;

-- The old unique key included week, which is null for playoff games; external_id
-- is the real key now.
alter table matchups drop constraint if exists matchups_year_week_home_franchise_id_away_franchise_id_key;

create index if not exists matchups_home_idx on matchups (home_franchise_id);
create index if not exists matchups_away_idx on matchups (away_franchise_id);

-- Each game as two franchise-shaped rows, now with the result spelled out.
-- (Replaces the version in schema.sql; same columns first, new ones added.)
create or replace view v_franchise_weeks with (security_invoker = on) as
  select m.id as matchup_id, m.year, m.week, m.kind,
         m.home_franchise_id as franchise_id, m.away_franchise_id as opponent_id,
         m.home_points as points, m.away_points as opp_points,
         m.round, m.round_order, m.conference, m.label,
         case when m.home_points > m.away_points then 'W'
              when m.home_points < m.away_points then 'L' else 'T' end as result
    from matchups m
   where m.home_franchise_id is not null
  union all
  select m.id, m.year, m.week, m.kind,
         m.away_franchise_id, m.home_franchise_id,
         m.away_points, m.home_points,
         m.round, m.round_order, m.conference, m.label,
         case when m.away_points > m.home_points then 'W'
              when m.away_points < m.home_points then 'L' else 'T' end
    from matchups m
   where m.away_franchise_id is not null;

-- All-time head-to-head, split regular season / playoffs (Wild Card, Conference
-- Championship, Championship). Bowl and consolation games are not recorded.
drop view if exists v_head_to_head;
create view v_head_to_head with (security_invoker = on) as
  select franchise_id, opponent_id,
         count(*)                                                  as games,
         count(*) filter (where result = 'W')                      as w,
         count(*) filter (where result = 'L')                      as l,
         count(*) filter (where result = 'T')                      as t,
         round(sum(points)::numeric, 1)                            as pf,
         round(sum(opp_points)::numeric, 1)                        as pa,
         count(*) filter (where kind = 'regular')                  as reg_games,
         count(*) filter (where kind = 'regular' and result = 'W') as reg_w,
         count(*) filter (where kind = 'regular' and result = 'L') as reg_l,
         count(*) filter (where kind = 'regular' and result = 'T') as reg_t,
         count(*) filter (where kind = 'playoff')                  as po_games,
         count(*) filter (where kind = 'playoff' and result = 'W') as po_w,
         count(*) filter (where kind = 'playoff' and result = 'L') as po_l,
         min(year) as first_met, max(year) as last_met
    from v_franchise_weeks
   where points is not null and opp_points is not null
     and kind in ('regular', 'playoff')
   group by franchise_id, opponent_id;

-- ───────────────────────── season point adjustments ─────────────────────────
-- Where a franchise's game scores don't add up to its official season points
-- (seasons.pf / seasons.pa) and no single game can be identified as the cause,
-- the difference is kept here, so games + adjustments = the official totals.
-- Game scores stay exactly as recorded.
create table if not exists season_point_adjustments (
  year         int  not null references league_seasons(year) on delete cascade,
  franchise_id uuid not null references franchises(id) on delete cascade,
  pf_adj       numeric(7,2) not null default 0,
  pa_adj       numeric(7,2) not null default 0,
  note         text,
  primary key (year, franchise_id)
);
alter table season_point_adjustments enable row level security;
drop policy if exists "public read" on season_point_adjustments;
create policy "public read" on season_point_adjustments for select to anon, authenticated using (true);
grant select on season_point_adjustments to anon, authenticated;

-- ───────────────────────── Team MVPs ─────────────────────────
create table if not exists team_mvps (
  id              uuid primary key default gen_random_uuid(),
  year            int  not null references league_seasons(year) on delete cascade,
  franchise_id    uuid not null references franchises(id) on delete cascade,
  player          text not null,
  points          numeric(7,2) not null,     -- regular-season total
  points_per_game numeric(6,2),
  espn_player_id  int,
  source          text,                      -- 'sheet' | 'espn-sync'
  external_id     text unique,
  created_at      timestamptz not null default now(),
  unique (year, franchise_id)
);

alter table team_mvps enable row level security;
drop policy if exists "public read" on team_mvps;
create policy "public read" on team_mvps for select to anon, authenticated using (true);
grant select on team_mvps to anon, authenticated;
grant select, insert, update on matchups, team_mvps to service_role;

commit;

notify pgrst, 'reload schema';
