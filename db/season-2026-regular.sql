-- HPFFL Archives — 2026 final regular season (Weeks 1-14), from ESPN.
-- Run after game-results.sql and seed-game-results-2014-2026.sql. Safe to re-run;
-- re-running after Thursday's Week 14 prize run also refreshes the POTW / TOTW counts.
--
-- Adds: Week 14 games; each franchise's final 2026 record, division record,
-- points for / against and division titles; the 2026 Team MVPs.
-- Teams are matched through espn_teams (ESPN team id -> franchise).
--
-- Playoff format check: division winners make the playoffs plus one wild card per
-- conference; the better division winner gets the bye; Points For breaks ties.
--   IFC: The Unforgiven (bye, 10-4, beats Thundercunt 10-4 on PF), Thundercunt, War Pigs
--   FFC: Peace Pipes (bye, 8-5-1), Eightball (FFC West winner, 7-7), Grim Outlook
--        (wild card, 7-7, PF over Greatest Show on Paper)
--   Wild Card (Week 15): Thundercunt vs War Pigs; Grim Outlook vs Eightball.

begin;

-- ───────── Week 14 games ─────────
insert into matchups (year, week, kind, label, home_franchise_id, home_points,
                      away_franchise_id, away_points, source, external_id)
select 2026, 14, 'regular', 'Week 14', h.franchise_id, v.hp, a.franchise_id, v.ap, 'espn',
       'espn:2026:14:' || v.h || '-' || v.a
  from (values
    (11,  99.7,  1,  77.4),
    ( 2,  69.2,  5,  66.1),
    ( 3, 141.3,  4, 121.3),
    (10,  95.9,  9, 100.7),
    (12,  64.8,  6, 107.8),
    (13, 116.5, 18, 162.0),
    (17, 101.7, 16,  85.2),
    ( 7,  77.6,  8, 106.6)
  ) as v(h, hp, a, ap)
  join espn_teams h on h.espn_team_id = v.h
  join espn_teams a on a.espn_team_id = v.a
on conflict (external_id) do update set home_points = excluded.home_points, away_points = excluded.away_points;

-- ───────── final regular-season records ─────────
insert into seasons (franchise_id, year, era, w, l, t, pf, pa, dw, dl, dt, div, potw, totw)
select e.franchise_id, 2026, 'espn', v.w, v.l, v.t, v.pf, v.pa, v.dw, v.dl, v.dt, v.div,
       coalesce((select sum(p.share) from weekly_prizes p where p.year = 2026 and p.franchise_id = e.franchise_id and p.prize = 'potw'), 0),
       coalesce((select sum(p.share) from weekly_prizes p where p.year = 2026 and p.franchise_id = e.franchise_id and p.prize = 'totw'), 0)
  from (values
    -- espn id, W, L, T, PF, PA, div W, div L, div T, division title
    ( 1,  6,  8, 0, 1267.1, 1326.1, 4, 2, 0, false),  -- Paranoid Androids     FFC West
    ( 2,  7,  6, 1, 1306.3, 1387.3, 3, 3, 0, false),  -- Dark Horse            IFC West
    ( 3,  9,  5, 0, 1309.2, 1265.7, 4, 2, 0, false),  -- Predator              IFC West
    ( 4, 10,  4, 0, 1373.2, 1271.4, 4, 2, 0, true ),  -- Thundercunt           IFC West
    ( 5,  5,  9, 0, 1357.2, 1370.3, 1, 5, 0, false),  -- Dallas Plowgirls      IFC West
    ( 6,  7,  7, 0, 1320.2, 1286.2, 3, 3, 0, false),  -- Nytebyrd              IFC East
    ( 7,  5,  9, 0, 1370.0, 1581.0, 2, 4, 0, false),  -- Bird of Flame         IFC East
    ( 8,  9,  5, 0, 1388.9, 1176.3, 3, 3, 0, false),  -- War Pigs              IFC East
    ( 9,  7,  7, 0, 1335.7, 1447.8, 1, 5, 0, true ),  -- Eightball             FFC West
    (10,  5,  9, 0, 1396.2, 1386.6, 3, 3, 0, false),  -- Franco's Fur Coats    FFC West
    (11,  4, 10, 0, 1053.2, 1381.2, 4, 2, 0, false),  -- Trainwreck            FFC West
    (12, 10,  4, 0, 1488.3, 1275.6, 4, 2, 0, true ),  -- The Unforgiven        IFC East
    (13,  5,  9, 0, 1419.6, 1421.6, 3, 3, 0, false),  -- Reservoir Dogs        FFC East
    (16,  8,  5, 1, 1350.5, 1299.8, 3, 3, 0, true ),  -- Peace Pipes           FFC East
    (17,  7,  7, 0, 1371.3, 1401.1, 3, 3, 0, false),  -- Greatest Show on Paper FFC East
    (18,  7,  7, 0, 1489.8, 1318.7, 3, 3, 0, false)   -- Grim Outlook          FFC East
  ) as v(espn_id, w, l, t, pf, pa, dw, dl, dt, div)
  join espn_teams e on e.espn_team_id = v.espn_id
on conflict (franchise_id, year) do update set
  era = excluded.era, w = excluded.w, l = excluded.l, t = excluded.t,
  pf = excluded.pf, pa = excluded.pa, dw = excluded.dw, dl = excluded.dl, dt = excluded.dt,
  div = excluded.div, potw = excluded.potw, totw = excluded.totw, updated_at = now();

update league_seasons set games = 14 where year = 2026;

-- ───────── 2026 Team MVPs (highest season total on the current roster) ─────────
insert into team_mvps (year, franchise_id, player, points, espn_player_id, source, external_id)
select 2026, e.franchise_id, v.player, v.points, v.pid, 'espn', 'espn:2026:mvp:t' || v.espn_id
  from (values
    ( 1, 'Jonathan Taylor',      217.0, 4242335),
    ( 2, 'C.J. Stroud',          316.8, 4432577),
    ( 3, 'Josh Allen',           332.3, 3918298),
    ( 4, 'Jared Goff',           311.2, 3046779),
    ( 5, 'Christian McCaffrey',  257.7, 3117251),
    ( 6, 'Brock Purdy',          338.0, 4361741),
    ( 7, 'Bryce Young',          286.3, 4685720),
    ( 8, 'Jaxon Smith-Njigba',   323.7, 4430878),
    ( 9, 'Joe Burrow',           381.9, 3915511),
    (10, 'Ja''Marr Chase',       212.6, 4362628),
    (11, 'Jacoby Brissett',      196.1, 2578570),
    (12, 'Kirk Cousins',         278.9,   14880),
    (13, 'Dak Prescott',         341.8, 2577417),
    (16, 'Trevor Lawrence',      269.2, 4360310),
    (17, 'Jahmyr Gibbs',         368.9, 4429795),
    (18, 'Jordan Love',          315.0, 4036378)
  ) as v(espn_id, player, points, pid)
  join espn_teams e on e.espn_team_id = v.espn_id
on conflict (year, franchise_id) do update set
  player = excluded.player, points = excluded.points, espn_player_id = excluded.espn_player_id,
  source = excluded.source, external_id = excluded.external_id;

commit;

-- Check 1: games vs. records — expect no rows.
with g as (
  select franchise_id,
         count(*) filter (where result = 'W') w, count(*) filter (where result = 'L') l,
         count(*) filter (where result = 'T') t, sum(points) pf, sum(opp_points) pa
    from v_franchise_weeks where year = 2026 and kind = 'regular' group by franchise_id
)
select f.name, g.w||'-'||g.l||'-'||g.t games, s.w||'-'||s.l||'-'||s.t season, g.pf, s.pf, g.pa, s.pa
  from g join seasons s on s.franchise_id = g.franchise_id and s.year = 2026
  join franchises f on f.id = g.franchise_id
 where (g.w, g.l, g.t) <> (s.w, s.l, s.t) or abs(g.pf - s.pf) > 0.05 or abs(g.pa - s.pa) > 0.05;

-- Check 2: final standings.
select f.name, s.w||'-'||s.l||'-'||s.t as record, s.pf, s.pa, s.dw||'-'||s.dl||'-'||s.dt as division,
       s.div as division_title, s.potw, s.totw, m.player as mvp, m.points as mvp_points
  from seasons s join franchises f on f.id = s.franchise_id
  left join team_mvps m on m.franchise_id = s.franchise_id and m.year = 2026
 where s.year = 2026
 order by s.w desc, s.pf desc;
