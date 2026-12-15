#!/usr/bin/env python3
"""HPFFL — nightly ESPN sync into the Supabase ledger.

Every run:
  * Acquisition fees: $3 per player added (free agent or waiver claim) on or
    after CHARGE_ADDS_FROM. Drops are free.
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
SEASON = int(os.environ.get("SEASON", "2026"))
# Adds before Week 1 kicks off are free (matches the accounting sheet).
CHARGE_ADDS_FROM = os.environ.get("CHARGE_ADDS_FROM", f"{SEASON}-09-10")
PRIZE_WEEKS = range(1, 15)          # weekly prizes: weeks 1-14
FEE = 3.0
PRIZE = 50.0
TZ = ZoneInfo("America/Chicago")

SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://wsvlicolbjwppnamuziw.supabase.co").rstrip("/")
PUBLIC_KEY = os.environ.get("SUPABASE_PUBLIC_KEY", "sb_publishable_Cf9vGH0Xe04pmN2Z9uXe3A_HhqvwlcR")
SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")

ESPN = (f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{SEASON}"
        f"/segments/0/leagues/{LEAGUE_ID}")
# ESPN wants a browser-like User-Agent. Supabase refuses a secret key on any
# request that looks like it came from a browser, so it gets a plain one.
ESPN_UA = "Mozilla/5.0 (HPFFL Archives ledger sync; +https://github.com/cdown512/hpffl)"
SERVER_UA = "hpffl-espn-sync/1.0 (python-urllib)"


# ───────────────────────── HTTP ─────────────────────────

def http(url, data=None, headers=None, method=None, ua=SERVER_UA):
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
        raise SystemExit(f"HTTP {e.code} for {url}\n{e.read().decode(errors='replace')[:800]}")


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


def fee_rows(txs, teams):
    cutoff = dt.datetime.fromisoformat(CHARGE_ADDS_FROM).replace(tzinfo=TZ)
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


def game_rows(teams):
    """Finished regular-season and playoff games, shaped for the matchups table."""
    j = espn({"view": ["mTeam", "mSettings", "mMatchupScore"]})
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


def sb_upsert(table, rows, key):
    """Insert rows, or update them when their external_id is already there."""
    if not rows:
        return
    h = sb_headers(key)
    h["Prefer"] = "resolution=merge-duplicates,return=minimal"
    for i in range(0, len(rows), 500):
        http(f"{SUPABASE_URL}/rest/v1/{table}?on_conflict=external_id", rows[i:i + 500], headers=h)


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

    teams = load_team_map(key)
    status = espn({"view": "mStatus"}).get("status") or {}
    latest = int(status.get("latestScoringPeriod") or 1)
    print(f"ESPN league {LEAGUE_ID}, {SEASON}: latest scoring period {latest}")

    fees, free_pre = fee_rows(fetch_transactions(latest + 1), teams)
    games, game_warnings = game_rows(teams)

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
    print(f"\nFees found: {len(fees)} rows  ({free_pre} pre-season adds before {CHARGE_ADDS_FROM} not charged)")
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

    if a.dry_run:
        print("\nDry run: nothing written.")
        return

    # Fees and prizes already in the database are skipped by external_id.
    sb_insert("ledger_entries", clean(fees), key)
    sb_insert("weekly_prizes", clean(prizes), key)
    sb_insert("ledger_entries", clean(prize_ledger), key)
    sb_upsert("matchups", games, key)
    record_run(key)
    print("\nWritten. Rows that were already there were skipped.")


if __name__ == "__main__":
    main()
