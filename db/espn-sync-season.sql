-- HPFFL Archives — let the ESPN sync keep the whole site current each season.
-- Run once in the Supabase SQL editor, after espn-sync.sql and game-results.sql.
-- Safe to re-run.
--
-- The sync now also writes, for the current season:
--   league_seasons  the season's row (created on the first run of a new season), and its champion
--   seasons         each franchise's record, points, division record, POTW / TOTW counts,
--                   division / conference / league titles and playoff record as they are decided
--   team_mvps       each roster's top regular-season scorer
--   franchises      league_seasons, counting the new season once a franchise plays in it
--   ledger_entries  1st-4th place prizes and the Chihuahua Bowl winner's fee waiver

begin;

-- Which season each franchise's league_seasons count runs through, so the sync adds a
-- new season exactly once. Today's counts run through 2025 (or the franchise's last season).
alter table franchises add column if not exists league_seasons_through int;
update franchises
   set league_seasons_through = least(coalesce(last_season, 2025), 2025)
 where league_seasons_through is null;

-- What the sync's service_role key may write.
grant select, insert, update on league_seasons, seasons to service_role;
grant select, insert, update on team_mvps, matchups to service_role;
grant select on weekly_prizes, league_fees to service_role;
-- Season-end prizes are upserted (a re-run can correct one), so the sync may also update ledger rows.
grant select, insert, update on ledger_entries to service_role;
grant update (league_seasons, league_seasons_through) on franchises to service_role;

commit;

notify pgrst, 'reload schema';

-- Check: every franchise has a starting point (expect 0).
select count(*) as franchises_missing_through from franchises where league_seasons_through is null;
