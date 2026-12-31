#!/usr/bin/env python3
"""HPFFL — nightly ESPN sync into the Supabase ledger.

Every run:
  * Acquisition fees: $3 per player added (free agent or waiver claim) from
    NFL kickoff on. Adds between the draft and Week 1 are free, the same as
    ESPN's Transaction Counter. Drops are free.
  * Trade fees: $3 to each team in a processed (upheld) trade. Vetoed and
    declined trades cost nothing.

Any day except Tuesday and Wednesday (America/Chicago), or with --force-prizes:
  * Weekly prizes for every finished week 1-14 not yet awarded:
    Team of the Week (highest team score) and Player of the Week (highest
    scoring starter, team defenses included), $50 each, split evenly on ties.
    Waiting until Thursday leaves time for ESPN's stat corrections; allowing
    Thursday through Monday means a missed run is caught up the next day.

Every run also records game results (the matchups table): every finished
regular-season game, and every finished Wild Card, Conference Championship and
Championship game. Bowl and consolation games are not recorded. Scores are
refreshed on each run, so stat corrections are picked up. A playoff game
between conferences before the Championship is flagged: that means ESPN's
bracket needs fixing by hand.

Every run also keeps the rest of the site current for the season:
  * league_seasons: the season's row (created on the first run of a new season),
    and its champion once the Championship is final.
  * seasons: each franchise's record, points for / against, division record,
    Team / Player of the Week counts, and - as they are decided - division
    titles (best record in the division after the regular season, Points For
    breaking ties), playoff record and points, conference and league titles.
    Playoff stats count only Wild Card, Conference Championship and Championship
    games, so a team stops adding playoff points once it is eliminated.
    The two final-week bowls are recorded as appearances and results only (no
    playoff record or points): the Miss Lilly Bowl (the two Conference
    Championship losers) and the Chihuahua Bowl (the losers'-bracket game that
    includes the team with the worst regular-season record).
  * Season-end prize money, into the ledger as each final-week game goes final:
    1st and 2nd place to the Championship winner and loser, 3rd and 4th to the
    Miss Lilly Bowl winner and loser (amounts from league_fees for the season),
    and the Chihuahua Bowl winner's transaction fees (adds + trades) waived.
  * team_mvps: each franchise's highest regular-season scorer on its current
    roster, kept current through the end of the regular season.
  * franchises.league_seasons: counts the new season once a franchise plays in it.

The season follows the calendar: August through December is that year's
season, January through July the one before. SEASON overrides it. Adds are free
until the Thursday after Labor Day (NFL kickoff); CHARGE_ADDS_FROM (an ISO date or
date-time, Central time) overrides it.

Every row carries an external_id, unique in the database, so re-sending
everything is harmless: rows already there are skipped. That also makes the
first run a full-season backfill.

Python 3.9+, standard library only.

  python3 scripts/espn_sync.py --dry-run [--force-prizes]   # report, write nothing
  python3 scripts/espn_sync.py                              # write (needs SUPABASE_SERVICE_KEY)

A dry run needs no secrets: it reads the public team map with the site's
publishable key.
"""
import argparse
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from zoneinfo import ZoneInfo

LEAGUE_ID = int(os.environ.get("ESPN_LEAGUE_ID", "315961"))
TZ = ZoneInfo("America/Chicago")


def season_from_calendar(today):
    """August-December is that year's season; January-July still belongs to last year's."""
    return today.year if today.month >= 8 else today.year - 1


SEASON_FIXED = bool(os.environ.get("SEASON", "").strip())
SEASON = int(os.environ["SEASON"]) if SEASON_FIXED else season_from_calendar(dt.datetime.now(TZ).date())
# Adds before Week 1 kicks off are free, matching ESPN's Transaction Counter.
CHARGE_ADDS_FROM = os.environ.get("CHARGE_ADDS_FROM", "").strip()


def nfl_kickoff(year):
    """The Thursday after Labor Day (the first Monday in September)."""
    d = dt.date(year, 9, 1)
    while d.weekday() != 0:
        d += dt.timedelta(days=1)
    return d + dt.timedelta(days=3)


def adds_charged_from(league=None):
    """When adds start costing: CHARGE_ADDS_FROM if set, else NFL kickoff (midnight CT)."""
    if CHARGE_ADDS_FROM:
        t = dt.datetime.fromisoformat(CHARGE_ADDS_FROM)
        return t if t.tzinfo else t.replace(tzinfo=TZ)
    k = nfl_kickoff(SEASON)
    return dt.datetime(k.year, k.month, k.day, tzinfo=TZ)
PRIZE_WEEKS = range(1, 15)          # weekly prizes: weeks 1-14
FEE = 3.0
PRIZE = 50.0

SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://wsvlicolbjwppnamuziw.supabase.co").rstrip("/")
PUBLIC_KEY = os.environ.get("SUPABASE_PUBLIC_KEY", "sb_publishable_Cf9vGH0Xe04pmN2Z9uXe3A_HhqvwlcR")
SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")

def espn_base(season):
    return (f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}"
            f"/segments/0/leagues/{LEAGUE_ID}")


ESPN = espn_base(SEASON)
# ESPN wants a browser-like User-Agent. Supabase refuses a secret key on any
# request that looks like it came from a browser, so it gets a plain one.
ESPN_UA = "Mozilla/5.0 (HPFFL Archives ledger sync; +https://github.com/cdown512/hpffl)"
SERVER_UA = "hpffl-espn-sync/1.0 (python-urllib)"


# ───────────────────────── HTTP ─────────────────────────

class HttpError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def http(url, data=None, headers=None, method=None, ua=SERVER_UA, soft=False):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method or ("POST" if body else "GET"))
    req.add_header("User-Agent", ua)
    req.add_header("Accept", "application/json")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        msg = f"HTTP {e.code} for {url}\n{e.read().decode(errors='replace')[:800]}"
        if soft:
            raise HttpError(e.code, msg)
        raise SystemExit(msg)


def espn(params):
    q = urllib.parse.urlencode(params, doseq=True)
    return http(f"{ESPN}?{q}", ua=ESPN_UA)


def sb_headers(key):
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def sb_get(path, key):
    return http(f"{SUPABASE_URL}/rest/v1/{path}", headers=sb_headers(key))


def sb_insert(table, rows, key):
    """Insert rows, skipping any whose external_id is already there."""
    if not rows:
        return
    h = sb_headers(key)
    h["Prefer"] = "resolution=ignore-duplicates,return=minimal"
    for i in range(0, len(rows), 500):
        http(f"{SUPABASE_URL}/rest/v1/{table}?on_conflict=external_id", rows[i:i + 500], headers=h)


# ───────────────────────── helpers ─────────────────────────

def ms_to_local(ms):
    return dt.datetime.fromtimestamp(ms / 1000, tz=dt.timezone.utc).astimezone(TZ)


def tx_when(t):
    return ms_to_local(t.get("processDate") or t.get("proposedDate"))


def load_team_map(key):
    rows = sb_get("espn_teams?select=espn_team_id,franchise_id,franchises(name)", key)
    if not rows:
        raise SystemExit("espn_teams is empty: run db/espn-sync.sql in Supabase first.")
    return {r["espn_team_id"]: (r["franchise_id"], (r.get("franchises") or {}).get("name", "?")) for r in rows}


# ───────────────────────── fees ─────────────────────────

def fetch_transactions(last_period):
    seen = {}
    for sp in range(0, last_period + 1):
        for t in espn({"view": "mTransactions2", "scoringPeriodId": sp}).get("transactions") or []:
            seen[t["id"]] = t
    return list(seen.values())


def fee_rows(txs, teams, cutoff):
    rows, free_preseason = [], 0

    # Player adds: one fee per added player.
    for t in txs:
        if t.get("type") not in ("FREEAGENT", "WAIVER") or t.get("status") != "EXECUTED":
            continue
        when = tx_when(t)
        for item in t.get("items") or []:
            if item.get("type") != "ADD":
                continue
            if when < cutoff:
                free_preseason += 1
                continue
            team = item.get("toTeamId") or t["teamId"]
            rows.append(ledger_row(teams, team, "acq_fee", FEE, when, t.get("scoringPeriodId"),
                                   f"espn:add:{t['id']}:{item.get('playerId')}",
                                   f"{'Waiver claim' if t['type'] == 'WAIVER' else 'Free agent add'} (ESPN player {item.get('playerId')})"))

    # Trades: an upheld trade is a processed one. The upheld record carries the
    # proposing team, the accept record(s) the other side.
    accepts = defaultdict(set)
    for t in txs:
        if t.get("type") == "TRADE_ACCEPT" and t.get("relatedTransactionId"):
            accepts[t["relatedTransactionId"]].add(t["teamId"])
    for t in txs:
        if t.get("type") != "TRADE_UPHOLD" or t.get("status") != "EXECUTED":
            continue
        trade_id = t["relatedTransactionId"]
        when = tx_when(t)
        for team in sorted({t["teamId"]} | accepts.get(trade_id, set())):
            rows.append(ledger_row(teams, team, "trade_fee", FEE, when, t.get("scoringPeriodId"),
                                   f"espn:trade:{trade_id}:{team}", "Trade processed"))
    return rows, free_preseason


def ledger_row(teams, espn_team, kind, amount, when, week, ext, desc):
    if espn_team not in teams:
        raise SystemExit(f"ESPN team {espn_team} is not in espn_teams — add it and re-run.")
    return {
        "year": SEASON, "franchise_id": teams[espn_team][0], "kind": kind, "amount": amount,
        "occurred_on": when.date().isoformat(), "week": week, "description": desc,
        "source": "espn-sync", "external_id": ext,
        "_team": espn_team,  # dropped before insert
    }


# ───────────────────────── game results ─────────────────────────

PLAYOFF_ROUNDS = {1: ("wild_card", "Wild Card"), 2: ("conference", "Championship"), 3: ("championship", "Championship")}


def game_rows(teams, j):
    """Finished regular-season and playoff games, shaped for the matchups table."""
    sched = j["settings"]["scheduleSettings"]
    reg = int(sched["matchupPeriodCount"])
    span = int(sched.get("playoffMatchupPeriodLength") or 1)
    divs = {d["id"]: d["name"] for d in sched.get("divisions") or []}
    conf = {t["id"]: (divs.get(t.get("divisionId")) or "")[:3] or None for t in j["teams"]}
    rows, warnings = [], []
    for m in j.get("schedule") or []:
        h, a = m.get("home"), m.get("away")
        if not h or not a or m.get("winner") in (None, "UNDECIDED"):
            continue                      # byes and games not finished yet
        mp, tier = m["matchupPeriodId"], m.get("playoffTierType") or "NONE"
        hid, aid = h["teamId"], a["teamId"]
        for t in (hid, aid):
            if t not in teams:
                raise SystemExit(f"ESPN team {t} is not in espn_teams — add it and re-run.")
        row = {"year": SEASON, "week": None, "kind": None, "round": None, "round_order": None,
               "conference": None, "label": None,
               "home_franchise_id": teams[hid][0], "home_points": round(float(h.get("totalPoints") or 0), 2),
               "away_franchise_id": teams[aid][0], "away_points": round(float(a.get("totalPoints") or 0), 2),
               "source": "espn", "external_id": f"espn:{SEASON}:{mp}:{hid}-{aid}"}
        if tier == "NONE" and mp <= reg:
            row.update(week=mp, kind="regular", label=f"Week {mp}")
        elif tier == "WINNERS_BRACKET":
            r = (mp - reg - 1) // span + 1
            if r not in PLAYOFF_ROUNDS:
                continue
            same = conf.get(hid) and conf.get(hid) == conf.get(aid)
            c = conf[hid] if same and r < 3 else None
            if r < 3 and not same:
                warnings.append(f"Playoff round {r} game crosses conferences: {teams[hid][1]} vs {teams[aid][1]} — check ESPN's bracket")
            rnd, word = PLAYOFF_ROUNDS[r]
            row.update(kind="playoff", round=rnd, round_order=r, conference=c,
                       label="Championship" if r == 3 else f"{c} {word}" if c else ("Wild Card" if r == 1 else "Conference Championship"))
        else:
            continue                      # bowl and consolation games aren't recorded
        rows.append(row)
    return rows, warnings


def sb_upsert(table, rows, key, on="external_id"):
    """Insert rows, or update the columns sent when the key is already there."""
    if not rows:
        return
    h = sb_headers(key)
    h["Prefer"] = "resolution=merge-duplicates,return=minimal"
    for i in range(0, len(rows), 500):
        http(f"{SUPABASE_URL}/rest/v1/{table}?on_conflict={on}", rows[i:i + 500], headers=h)


# ───────────────────────── season summary ─────────────────────────

def season_rows(teams, league, games, prize_counts):
    """Each franchise's season so far, shaped for the seasons table.

    Division titles are set once every regular-season game is final; playoff,
    conference and league results as each round finishes."""
    sched = league["settings"]["scheduleSettings"]
    reg = int(sched["matchupPeriodCount"])
    div_of = {t["id"]: t.get("divisionId") for t in league["teams"]}
    espn_of = {fid: tid for tid, (fid, _) in teams.items()}
    acc = {t["id"]: dict(w=0, l=0, t=0, pf=0.0, pa=0.0, dw=0, dl=0, dt=0,
                         pw=0, pg=0, ppf=0.0, ppa=0.0, conf=False, champ=False, div=False,
                         mlw=0, mla=0, cbl=0, cba=0)
           for t in league["teams"]}
    conf_losers = set()
    reg_games, champion = 0, None
    for g in games:
        h, a = espn_of[g["home_franchise_id"]], espn_of[g["away_franchise_id"]]
        hp, ap = g["home_points"], g["away_points"]
        for me, op, mine, theirs in ((h, a, hp, ap), (a, h, ap, hp)):
            r = acc[me]
            res = "w" if mine > theirs else ("l" if mine < theirs else "t")
            if g["kind"] == "regular":
                r[res] += 1
                r["pf"] += mine
                r["pa"] += theirs
                if div_of.get(me) is not None and div_of.get(me) == div_of.get(op):
                    r["d" + res] += 1
            else:
                r["pg"] += 1
                r["ppf"] += mine
                r["ppa"] += theirs
                if res == "l" and g["round_order"] == 2:
                    conf_losers.add(me)
                if res == "w":
                    r["pw"] += 1
                    if g["round_order"] == 2:
                        r["conf"] = True
                    if g["round_order"] == 3:
                        r["champ"] = True
                        champion = g["home_franchise_id"] if me == h else g["away_franchise_id"]
        if g["kind"] == "regular":
            reg_games += 1

    reg_done = reg_games >= reg * len(league["teams"]) // 2
    if reg_done:
        best = {}
        for tid, r in acc.items():
            n = r["w"] + r["l"] + r["t"]
            key = ((r["w"] + 0.5 * r["t"]) / n if n else 0, r["pf"])
            d = div_of.get(tid)
            if d is not None and (d not in best or key > best[d][0]):
                best[d] = (key, tid)
        for _, tid in best.values():
            acc[tid]["div"] = True

    # Bowls, in the final playoff week. Not playoff games: appearances and results only.
    bowls = []
    span = int(sched.get("playoffMatchupPeriodLength") or 1)
    final_mp = reg + 3 * span
    worst = None
    if reg_done:
        worst = min(acc, key=lambda tid: ((acc[tid]["w"] + 0.5 * acc[tid]["t"]) / max(1, acc[tid]["w"] + acc[tid]["l"] + acc[tid]["t"]), acc[tid]["pf"]))
    for m in league.get("schedule") or []:
        h, a = m.get("home"), m.get("away")
        if m.get("matchupPeriodId") != final_mp or not h or not a:
            continue
        ids, tier = {h["teamId"], a["teamId"]}, m.get("playoffTierType")
        if tier == "WINNERS_CONSOLATION_LADDER" and len(conf_losers) == 2 and ids == conf_losers:
            bowl, att, res = "Miss Lilly Bowl", "mla", "mlw"
        elif tier == "LOSERS_CONSOLATION_LADDER" and worst in ids:
            bowl, att, res = "Chihuahua Bowl", "cba", "cbl"
        else:
            continue
        for tid in ids:
            acc[tid][att] = 1
        w = m.get("winner")
        decided = w in ("HOME", "AWAY")
        if decided:
            win, lose = (h["teamId"], a["teamId"]) if w == "HOME" else (a["teamId"], h["teamId"])
            acc[win if res == "mlw" else lose][res] = 1
        bowls.append((bowl, h["teamId"], a["teamId"], w if decided else None))

    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    rows = []
    for tid, r in acc.items():
        if tid not in teams:
            raise SystemExit(f"ESPN team {tid} is not in espn_teams — add it and re-run.")
        fid = teams[tid][0]
        rows.append({
            "franchise_id": fid, "year": SEASON, "era": "espn",
            "w": r["w"], "l": r["l"], "t": r["t"], "pf": round(r["pf"], 2), "pa": round(r["pa"], 2),
            "dw": r["dw"], "dl": r["dl"], "dt": r["dt"], "div": r["div"],
            "pw": r["pw"], "pg": r["pg"], "ppf": round(r["ppf"], 2), "ppa": round(r["ppa"], 2),
            "conf": r["conf"], "champ": r["champ"],
            "mlw": r["mlw"], "mla": r["mla"], "cbl": r["cbl"], "cba": r["cba"],
            "potw": prize_counts.get((fid, "potw"), 0), "totw": prize_counts.get((fid, "totw"), 0),
            "updated_at": stamp, "_team": tid,
        })
    return rows, reg, reg_done, champion, bowls


PLACE_DEFAULTS = {"1st place": 1700.0, "2nd place": 800.0, "3rd place": 350.0, "4th place": 150.0}


def place_amounts(key):
    """Playoff prize amounts in force for SEASON, from league_fees (falls back to today's)."""
    out = dict(PLACE_DEFAULTS)
    rows = sb_get("league_fees?select=label,amount,effective_from,effective_to&kind=eq.playoff_prize", key) or []
    for r in rows:
        lo, hi = r.get("effective_from") or 0, r.get("effective_to") or 9999
        if lo <= SEASON <= hi and r.get("label") in out:
            out[r["label"]] = float(r["amount"])
    return out


def playoff_prize_rows(teams, games, bowls, fees, amounts):
    """Season-end prize ledger rows for every final-week result that is in."""
    espn_of = {fid: tid for tid, (fid, _) in teams.items()}
    rows = []

    def add(place, tid, amount, desc):
        rows.append({"year": SEASON, "franchise_id": teams[tid][0], "kind": "playoff_prize",
                     "amount": -round(amount, 2), "description": desc,
                     "occurred_on": dt.datetime.now(TZ).date().isoformat(),
                     "source": "espn-sync", "external_id": f"espn:{SEASON}:playoff-prize:{place}", "_team": tid})

    for g in games:
        if g["kind"] == "playoff" and g["round_order"] == 3 and g["home_points"] != g["away_points"]:
            h, a = espn_of[g["home_franchise_id"]], espn_of[g["away_franchise_id"]]
            win, lose = (h, a) if g["home_points"] > g["away_points"] else (a, h)
            add("1st", win, amounts["1st place"], f"{SEASON} HPFFL Champion — 1st place prize")
            add("2nd", lose, amounts["2nd place"], f"{SEASON} runner-up — 2nd place prize")
    for bowl, h, a, w in bowls:
        if not w:
            continue
        win, lose = (h, a) if w == "HOME" else (a, h)
        if bowl == "Miss Lilly Bowl":
            add("3rd", win, amounts["3rd place"], f"{SEASON} 3rd place prize")
            add("4th", lose, amounts["4th place"], f"{SEASON} 4th place prize")
        elif bowl == "Chihuahua Bowl":
            waived = sum(f["amount"] for f in fees if f["_team"] == win)
            add("chihuahua", win, waived, f"Chihuahua Bowl winner — transaction fees waived (${waived:,.0f})")
    return rows


def mvp_rows(teams, league, latest, reg):
    """Each roster's top regular-season scorer. Season totals from ESPN, less any
    playoff week it lists; kept current through the week after the regular season,
    then left as they are."""
    if latest > reg + 1:
        return []
    rows = []
    for t in league["teams"]:
        best = None
        for e in (t.get("roster") or {}).get("entries") or []:
            p = (e.get("playerPoolEntry") or {}).get("player") or {}
            season = post = 0.0
            for st in p.get("stats") or []:
                if st.get("seasonId") != SEASON or st.get("statSourceId") != 0:
                    continue
                if st.get("statSplitTypeId") == 0:
                    season = float(st.get("appliedTotal") or 0)
                elif st.get("statSplitTypeId") == 1 and (st.get("scoringPeriodId") or 0) > reg:
                    post += float(st.get("appliedTotal") or 0)
            pts = round(season - post, 1)
            if best is None or pts > best[0]:
                best = (pts, p.get("fullName"), p.get("id"))
        if best and best[1] and t["id"] in teams:
            rows.append({"year": SEASON, "franchise_id": teams[t["id"]][0], "player": best[1], "points": best[0],
                         "espn_player_id": best[2], "source": "espn", "external_id": f"espn:{SEASON}:mvp:t{t['id']}",
                         "_team": t["id"]})
    return rows


# ───────────────────────── weekly prizes ─────────────────────────

BENCH_SLOTS = {20, 21}  # bench, injured reserve


def week_results(week):
    j = espn({"view": ["mMatchupScore", "mBoxscore"], "scoringPeriodId": week})
    games = [m for m in j.get("schedule") or [] if m.get("matchupPeriodId") == week]
    if not games or any(m.get("winner") in (None, "UNDECIDED") for m in games):
        return None  # not finished
    team_scores, starters = [], []
    for m in games:
        for side in ("home", "away"):
            s = m.get(side)
            if not s:
                continue
            team_scores.append((s["teamId"], round(float(s.get("totalPoints") or 0), 2)))
            for e in (s.get("rosterForCurrentScoringPeriod") or {}).get("entries") or []:
                if e.get("lineupSlotId") in BENCH_SLOTS:
                    continue
                p = e["playerPoolEntry"]
                starters.append((s["teamId"], p["player"]["id"], p["player"]["fullName"],
                                 round(float(p.get("appliedStatTotal") or 0), 2)))
    return team_scores, starters


def prize_rows(week, teams):
    res = week_results(week)
    if res is None:
        return None
    team_scores, starters = res
    prizes, ledger = [], []

    top = max(p for _, p in team_scores)
    winners = [t for t, p in team_scores if p == top]
    for t in winners:
        prizes.append(prize_row(teams, week, "totw", t, len(winners), top, None, None))

    best = max(p for *_, p in starters)
    stars = [(t, pid, name) for t, pid, name, p in starters if p == best]
    for t, pid, name in stars:
        prizes.append(prize_row(teams, week, "potw", t, len(stars), best, pid, name))

    for p in prizes:
        label = "Team of the Week" if p["prize"] == "totw" else f"Player of the Week: {p['player']}"
        split = f" (split {p['_ways']} ways)" if p["_ways"] > 1 else ""
        ledger.append({
            "year": SEASON, "franchise_id": p["franchise_id"], "kind": "weekly_prize",
            "amount": -p["amount"], "week": week, "description": f"Week {week} {label}{split}",
            "source": "espn-sync", "external_id": "ledger:" + p["external_id"],
            "occurred_on": dt.datetime.now(TZ).date().isoformat(), "_team": p["espn_team_id"],
        })
    return prizes, ledger


def prize_row(teams, week, prize, espn_team, ways, points, player_id, player):
    if espn_team not in teams:
        raise SystemExit(f"ESPN team {espn_team} is not in espn_teams — add it and re-run.")
    who = player_id if prize == "potw" else espn_team
    return {
        "year": SEASON, "week": week, "prize": prize, "franchise_id": teams[espn_team][0],
        "share": round(1 / ways, 2), "amount": round(PRIZE / ways, 2), "points": points,
        "player": player, "espn_player_id": player_id, "espn_team_id": espn_team,
        "note": f"split {ways} ways" if ways > 1 else None,
        "external_id": f"espn:{SEASON}:w{week}:{prize}:{who}:{espn_team}",
        "_ways": ways,
    }


# ───────────────────────── main ─────────────────────────

def record_run(key):
    """Stamp this run's time in sync_status (shown as "Last updated" on the Accounting page)."""
    h = sb_headers(key)
    h["Prefer"] = "resolution=merge-duplicates,return=minimal"
    row = {"job": "espn-sync",
           "last_run_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "trigger": os.environ.get("GITHUB_EVENT_NAME", "manual")}
    http(f"{SUPABASE_URL}/rest/v1/sync_status?on_conflict=job", [row], headers=h)


def count_league_season(key, franchise_ids):
    """Add this season to each playing franchise's league_seasons count, once."""
    if not franchise_ids:
        return
    ids = ",".join(franchise_ids)
    rows = sb_get(f"franchises?select=id,league_seasons,league_seasons_through&id=in.({ids})", key) or []
    h = sb_headers(key)
    h["Prefer"] = "return=minimal"
    for f in rows:
        through = f.get("league_seasons_through")
        if through is None or through >= SEASON:
            continue
        patch = {"league_seasons": (f.get("league_seasons") or 0) + 1, "league_seasons_through": SEASON}
        http(f"{SUPABASE_URL}/rest/v1/franchises?id=eq.{f['id']}", patch, headers=h, method="PATCH")


def clean(rows):
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    ap.add_argument("--force-prizes", action="store_true", help="award finished weeks even on a Tuesday or Wednesday")
    a = ap.parse_args()

    if not a.dry_run and not SERVICE_KEY:
        raise SystemExit("SUPABASE_SERVICE_KEY is not set (use --dry-run to test without it).")
    key = SERVICE_KEY or PUBLIC_KEY

    global SEASON, ESPN
    teams = load_team_map(key)
    views = {"view": ["mStatus", "mTeam", "mSettings", "mMatchupScore", "mRoster"]}
    try:
        league = http(f"{ESPN}?{urllib.parse.urlencode(views, doseq=True)}", ua=ESPN_UA, soft=True)
    except HttpError as e:
        # A new season ESPN hasn't opened yet (the league renews before the draft):
        # stay on the last one until it does.
        if SEASON_FIXED or e.code not in (400, 404):
            raise SystemExit(str(e))
        print(f"ESPN has no {SEASON} season for league {LEAGUE_ID} yet; staying on {SEASON - 1}.")
        SEASON -= 1
        ESPN = espn_base(SEASON)
        league = espn(views)
    status = league.get("status") or {}
    latest = int(status.get("latestScoringPeriod") or 1)
    cutoff = adds_charged_from(league)
    print(f"ESPN league {LEAGUE_ID}, {SEASON}: latest scoring period {latest} "
          f"(adds charged from {cutoff:%Y-%m-%d %H:%M} CT{'' if CHARGE_ADDS_FROM else ', NFL kickoff'})")

    fees, free_pre = fee_rows(fetch_transactions(latest + 1), teams, cutoff)
    games, game_warnings = game_rows(teams, league)

    prizes, prize_ledger = [], []
    prize_day = dt.datetime.now(TZ).weekday() not in (1, 2)   # not Tuesday / Wednesday
    if prize_day or a.force_prizes:
        awarded = {r["week"] for r in sb_get(f"weekly_prizes?select=week&year=eq.{SEASON}", key) or []}
        for w in PRIZE_WEEKS:
            if w in awarded or w > latest:
                continue
            r = prize_rows(w, teams)
            if r is None:
                print(f"Week {w}: not finished yet")
                continue
            prizes += r[0]
            prize_ledger += r[1]
    else:
        print("Weekly prizes: Tuesday/Wednesday, waiting for stat corrections (use --force-prizes)")

    # ── report ──
    tot = defaultdict(lambda: {"trades": 0.0, "acq": 0.0, "weekly": 0.0})
    for r in fees:
        tot[r["_team"]]["trades" if r["kind"] == "trade_fee" else "acq"] += r["amount"]
    for r in prize_ledger:
        tot[r["_team"]]["weekly"] += -r["amount"]
    print(f"\nFees found: {len(fees)} rows  ({free_pre} adds before {cutoff:%Y-%m-%d %H:%M} CT not charged)")
    print(f"Weekly prizes to award: {len(prizes)} rows, weeks {sorted({p['week'] for p in prizes}) or '-'}\n")
    print(f"{'Team':<26}{'Trades':>9}{'Acquired':>10}{'Weekly':>9}")
    for t in sorted(tot, key=lambda t: teams[t][1]):
        v = tot[t]
        print(f"{teams[t][1]:<26}{v['trades']:>9.2f}{v['acq']:>10.2f}{v['weekly']:>9.2f}")
    s = {k: sum(v[k] for v in tot.values()) for k in ("trades", "acq", "weekly")}
    print(f"{'TOTAL':<26}{s['trades']:>9.2f}{s['acq']:>10.2f}{s['weekly']:>9.2f}")
    for p in prizes:
        who = p["player"] or "team score"
        print(f"  Week {p['week']:>2} {p['prize'].upper()}  {teams[p['espn_team_id']][1]:<24} {who:<24} {p['points']:>7.2f}  ${p['amount']:.2f}")

    reg_games = [g for g in games if g["kind"] == "regular"]
    po_games = [g for g in games if g["kind"] == "playoff"]
    print(f"\nGames: {len(reg_games)} regular season (through week {max([g['week'] for g in reg_games] or [0])}), {len(po_games)} playoff")
    for g in po_games:
        print(f"  {g['label']:<18} {g['home_points']:>7.2f} - {g['away_points']:<7.2f} ({g['external_id']})")
    for w in game_warnings:
        print("  WARNING:", w)

    # ── season summary ──
    counts = defaultdict(float)
    for r in (sb_get(f"weekly_prizes?select=franchise_id,prize,share&year=eq.{SEASON}", key) or []) + prizes:
        counts[(r["franchise_id"], r["prize"])] += float(r.get("share") or 0)
    seasons, reg, reg_done, champion, bowls = season_rows(teams, league, games, counts)
    mvps = mvp_rows(teams, league, latest, reg)
    season_prizes = playoff_prize_rows(teams, games, bowls, fees, place_amounts(key))
    league_row = {"year": SEASON, "era": "espn", "teams": len(league["teams"]), "games": reg}
    if champion:
        league_row["champ_franchise_id"] = champion
    any_games = any(g["kind"] == "regular" for g in games)
    mvp_of = {m["_team"]: m for m in mvps}
    print(f"\nStandings{' (final regular season)' if reg_done else ''}:")
    print(f"{'Team':<26}{'W-L-T':>8}{'PF':>9}{'PA':>9}{'Div':>7}  {'Titles':<16}{'POTW':>5}{'TOTW':>5}  MVP")
    for r in sorted(seasons, key=lambda r: (-(r["w"] + 0.5 * r["t"]), -r["pf"])):
        titles = " ".join(k for k in ("div", "conf", "champ") if r[k]) + (f" PO {r['pw']}-{r['pg'] - r['pw']}" if r["pg"] else "")
        m = mvp_of.get(r["_team"])
        print(f"{teams[r['_team']][1]:<26}{r['w']}-{r['l']}-{r['t']:<4}{r['pf']:>9.1f}{r['pa']:>9.1f}"
              f"{str(r['dw']) + '-' + str(r['dl']) + '-' + str(r['dt']):>7}  {titles:<16}{r['potw']:>5g}{r['totw']:>5g}  "
              f"{(m['player'] + ' ' + str(m['points'])) if m else '(kept)'}")
    if champion:
        print("Champion:", next(n for f, n in teams.values() if f == champion))
    for bowl, bh, ba, bw in bowls:
        result = "not final yet" if not bw else (teams[bh if bw == "HOME" else ba][1] + " won")
        print(f"{bowl}: {teams[bh][1]} vs {teams[ba][1]} - {result}")
    for r in season_prizes:
        print(f"  Prize: {teams[r['_team']][1]:<24} ${-r['amount']:>9,.2f}  {r['description']}")

    if a.dry_run:
        print("\nDry run: nothing written.")
        return

    # The season's league row first: everything else refers to it.
    sb_upsert("league_seasons", [league_row], key, on="year")
    # Fees and prizes already in the database are skipped by external_id.
    sb_insert("ledger_entries", clean(fees), key)
    sb_insert("weekly_prizes", clean(prizes), key)
    sb_insert("ledger_entries", clean(prize_ledger), key)
    sb_upsert("matchups", games, key)
    if any_games:
        sb_upsert("seasons", clean(seasons), key, on="franchise_id,year")
        sb_upsert("team_mvps", clean(mvps), key)
        sb_upsert("ledger_entries", clean(season_prizes), key)
        count_league_season(key, [r["franchise_id"] for r in seasons if r["w"] + r["l"] + r["t"] > 0])
    record_run(key)
    print("\nWritten. Rows that were already there were skipped.")


if __name__ == "__main__":
    main()
