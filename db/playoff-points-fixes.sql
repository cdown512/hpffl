-- HPFFL Archives — playoff points corrections. Safe to re-run.
-- Run after the game-results seed files.
--
-- Playoff points for/against count Wild Card, Conference Championship and
-- Championship games only. These 7 season values (carried over from the Raw Data
-- sheet) disagree with the game scores; in each case the opponents' own totals
-- agree with the games, so the season value is set to the game total.
--
--   2004 Predator        PA 268 -> 204
--   2006 Predator        PF 260 -> 140   (Miss Lilly Bowl points had been included)
--   2006 Peace Pipes     PF 182 -> 108   (Miss Lilly Bowl points had been included)
--   2006 Eightball       PA 270 -> 260
--   2007 Chuck 'n Ducks  PF 135 -> 72    (Miss Lilly Bowl points had been included)
--   2020 Eightball       PA 224 -> 204
--   2021 Trainwreck      PF 315 -> 314

begin;

update seasons s set ppf = v.ppf, ppa = v.ppa
  from (values
    (2004, 'Predator',        344, 204),
    (2006, 'Predator',        140, 169),
    (2006, 'Peace Pipes',     108, 113),
    (2006, 'Eightball',       227, 260),
    (2007, 'Chuck ''n Ducks',  72,  88),
    (2020, 'Eightball',       200, 204),
    (2021, 'Trainwreck',      314, 258)
  ) as v(year, team, ppf, ppa)
 where s.year = v.year and s.franchise_id = franchise_by_alias(v.team);

commit;

-- Check: every playoff team-season with recorded games, season totals vs games.
-- Expect no rows.
with g as (
  select franchise_id, year, sum(points) as pf, sum(opp_points) as pa, count(*) as pg
    from v_franchise_weeks where kind = 'playoff' group by franchise_id, year
)
select g.year, f.name, g.pf as pf_games, s.ppf, g.pa as pa_games, s.ppa
  from g join seasons s on s.franchise_id = g.franchise_id and s.year = g.year
  join franchises f on f.id = g.franchise_id
 where abs(g.pf - s.ppf) > 0.05 or abs(g.pa - s.ppa) > 0.05
 order by g.year, f.name;
