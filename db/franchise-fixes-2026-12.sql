-- HPFFL Archives — franchise record fixes (December 2026). Safe to re-run.

begin;

-- "Fat Lady's Fake Baby" (ESPN name in 2018, 2020 and 2021) is Franco's Fur Coats.
update franchises
   set former_names = array_append(former_names, 'Fat Lady''s Fake Baby')
 where name = 'Franco''s Fur Coats'
   and not ('Fat Lady''s Fake Baby' = any(former_names));

insert into franchise_aliases (alias, franchise_id)
select 'Fat Lady''s Fake Baby', id from franchises where name = 'Franco''s Fur Coats'
on conflict (alias) do update set franchise_id = excluded.franchise_id;

-- 2018 Chihuahua Bowl: played (and lost) by Franco's Fur Coats under that name,
-- but recorded on Fat Lady's Maestro's otherwise-empty 2018 row.
update seasons s
   set cba = 1, cbl = 1
  from franchises f
 where f.id = s.franchise_id and f.name = 'Franco''s Fur Coats' and s.year = 2018;

update seasons s
   set cba = 0, cbl = 0
  from franchises f
 where f.id = s.franchise_id and f.name = 'Fat Lady''s Maestro' and s.year = 2018;

commit;

-- Check
select f.name, f.former_names from franchises f where f.name = 'Franco''s Fur Coats';
select f.name, s.year, s.w || '-' || s.l || '-' || s.t as rec, s.cba, s.cbl
  from seasons s join franchises f on f.id = s.franchise_id
 where s.year = 2018 and f.name in ('Franco''s Fur Coats', 'Fat Lady''s Maestro');
