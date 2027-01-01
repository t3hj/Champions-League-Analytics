"""Command-line interface for Champions League Analytics.

Usage (from the repository root):
    python run.py refresh [--full]
    python run.py table
    python run.py team <name>
    python run.py fixtures [--team <name>] [--limit N]
"""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import espn as espn_mod
from .espn import (
    EspnClient,
    parse_athlete,
    parse_athlete_ids,
    parse_athlete_season_stats,
    parse_event,
    parse_key_events,
    parse_standings_entry,
    parse_team,
)
from .form import form_string
from .models import canonical_id
from .store import Store

UCL = espn_mod.UCL
SEASON = espn_mod.SEASON

def _warn_if_stale(store):
    """Say so when the cache is old. The dashboard banners stale
    data, but the CLI printed projections and a best XI from a
    frozen cache with no warning at all (only the table printed
    a data-as-of line). Thresholds match the dashboard: the
    full refresh runs Wednesdays and Sundays, so five days
    without one means a refresh was missed; injury data is
    refreshed daily, so three days without it is stale."""
    now = datetime.now(timezone.utc)
    for key, label, max_days in (
        ("last_refresh", "data", 5),
        ("last_injuries_refresh", "injury data", 3),
    ):
        stamp = store.get_meta(key)
        if stamp is not None and not isinstance(stamp, str):
            print(f"Warning: {label} timestamp {stamp!r} is "
                  "unreadable — run 'python run.py refresh'.")
            continue
        if not stamp:
            print(f"Warning: no {label} refresh timestamp — run "
                  "'python run.py refresh' before acting on this.")
            continue
        try:
            at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            print(f"Warning: {label} timestamp {stamp!r} is "
                  "unreadable — run 'python run.py refresh'.")
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if at - now > timedelta(hours=1):
            print(f"Warning: {label} timestamp {stamp} is in the "
                  "future — its age cannot be trusted.")
        elif now - at >= timedelta(days=max_days):
            age = (now - at).days
            print(f"Warning: stale {label} — last refreshed {stamp} "
                  f"({age} days ago). Run 'python run.py refresh' "
                  "before acting on this.")


def _whole(value):
    """A whole non-negative count for display, or "?".

    int() truncated 2.9 goals to 2 and crashed on inf/None;
    a fractional or corrupt count is unknown, not a smaller
    plausible one."""
    if isinstance(value, bool):
        return "?"
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return "?"
    import math

    if not math.isfinite(number) or number < 0 \
            or not number.is_integer():
        return "?"
    return int(number)


def _upcoming_matchday_dates(days_ahead=75):
    """Tuesdays and Wednesdays in the window — the days UCL matches
    are played. The team-schedule endpoint only lists played matches,
    so fixtures come from the scoreboard on these dates."""
    today = datetime.now(timezone.utc).date()
    dates = []
    for offset in range(days_ahead + 1):
        day = today + timedelta(days=offset)
        if day.weekday() in (1, 2):  # Tuesday, Wednesday
            dates.append(day.strftime("%Y%m%d"))
    return dates


def _fetch_many(label, fetch, items, max_workers=12):
    """Fetch every item in parallel, tolerating failures.

    Returns a list aligned with items, with None where a fetch
    failed. One flaky schedule or scoreboard must not crash the
    whole refresh and freeze the dashboard: partial data beats
    no publish, and the cached rows for the failed items stay.
    """
    items = list(items)
    if not items:
        return []

    def _one(item):
        try:
            return fetch(item)
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        results = list(pool.map(_one, items))
    failed = sum(1 for r in results if r is None)
    if failed:
        print(
            f"  Warning: {failed}/{len(items)} {label} fetches "
            "failed; keeping cached data for those."
        )
    return results


def _collect_matches(payloads, league, matches, seen):
    """Parse events from schedule/scoreboard payloads (skipping
    failed fetches and unparseable events) into matches."""
    for payload in payloads:
        if not isinstance(payload, dict):
            # A garbled (non-object) payload crashed the whole
            # refresh on .get; it is a failed fetch, not a reason
            # to lose every other schedule.
            continue
        events = payload.get("events", [])
        for raw_event in events if isinstance(events, list) else []:
            try:
                match = parse_event(raw_event, league)
                espn_id = match["espn_id"]
                if espn_id in seen:
                    continue
                seen.add(espn_id)
            except Exception:
                continue
            matches.append(match)
    return matches


def _refresh_league(client, store, league, fetch_schedules=True,
                    seasons=(SEASON,)):
    """Fetch a league's teams, standings and (for UCL) every team's
    schedule into the cache. Returns (teams, standings rows, matches,
    landed). landed is True only when fresh teams, standings and
    (where schedules are fetched) matches actually arrived: the
    cached fallbacks below keep the app working, but they are old
    data and must not let the caller stamp the cache as fresh.

    Schedules are fetched for the current season plus the given past
    seasons, so head-to-head history covers more than the current
    campaign. Standings are always the current season only."""
    teams_landed = False
    standings_landed = False
    try:
        teams_raw = client.teams(league)
        league_teams = [
            parse_team(t["team"])
            for t in teams_raw["sports"][0]["leagues"][0]["teams"]
        ]
    except Exception as exc:
        league_teams = store.teams(league)
        if not league_teams:
            raise
        print(f"  Warning: could not fetch {league} teams ({exc}); "
              "using the cached teams.")
    else:
        if league_teams:
            store.upsert_teams(league_teams, league)
            teams_landed = True

    try:
        standings_raw = client.standings(league)
        entries = []
        for group in standings_raw.get("children", []):
            for entry in group.get("standings", {}).get("entries", []):
                entries.append(parse_standings_entry(entry))
    except Exception as exc:
        entries = []
        print(f"  Warning: could not fetch {league} standings "
              f"({exc}); keeping the cached table.")
    if entries:
        store.upsert_standings(entries, league)
        standings_landed = True
    else:
        entries = store.standings(league)

    matches = []
    seen = set()
    if fetch_schedules:
        for season in seasons:
            schedules = _fetch_many(
                f"{league} schedule",
                lambda t, season=season: client.team_schedule(
                    league, t["espn_id"], season=season
                ),
                league_teams,
            )
            _collect_matches(schedules, league, matches, seen)
        # Fixtures: the schedule endpoint only returns played matches,
        # so sweep the scoreboard over upcoming matchdays.
        boards = _fetch_many(
            f"{league} scoreboard",
            lambda d: client.scoreboard(league, date=d),
            _upcoming_matchday_dates(),
        )
        _collect_matches(boards, league, matches, seen)
        if matches:
            store.upsert_matches(matches)

    landed = teams_landed and standings_landed and (
        not fetch_schedules or bool(matches))
    return league_teams, entries, matches, landed


def _refresh_cups(client, store, ucl_teams):
    """Fetch every UCL club's domestic cup competitions (teams +
    schedules), so all-competition form covers cup games too.
    Returns {team espn_id: [cup league slugs]}."""
    ucl_ids = {t["espn_id"] for t in ucl_teams}
    team_to_cups = {}

    def _fetch_cup(league):
        try:
            raw = client.teams(league)
        except Exception as exc:
            print(f"  Warning: could not fetch {league} ({exc}); skipping.")
            return None
        cup_teams = [
            parse_team(t["team"])
            for t in raw["sports"][0]["leagues"][0]["teams"]
        ]
        return league, [t for t in cup_teams if t["espn_id"] in ucl_ids]

    with ThreadPoolExecutor(max_workers=8) as pool:
        cup_results = list(pool.map(_fetch_cup, espn_mod.CUP_LEAGUES))
    wanted = []
    for result in cup_results:
        if result is None:
            continue
        league, club_teams = result
        for team in club_teams:
            team_to_cups.setdefault(team["espn_id"], []).append(league)
            wanted.append((team, league))
    schedules = _fetch_many(
        "club schedule",
        lambda item: client.team_schedule(item[1], item[0]["espn_id"]),
        wanted,
    )
    matches, seen = [], set()
    for (team, league), schedule in zip(wanted, schedules):
        _collect_matches([schedule], league, matches, seen)
    if matches:
        store.upsert_matches(matches)
    print(
        f"Cup competitions: {len(wanted)} club entries, "
        f"{len(matches)} cup matches."
    )
    return team_to_cups


def _fetch_athlete(client, athlete_id):
    """Fetch one athlete's profile and season stats. Returns
    (player dict, stats dict) or None on failure."""
    try:
        raw = client.athlete(UCL, athlete_id)
        player = parse_athlete(raw)
    except Exception:
        return None
    try:
        stats_raw = client.athlete_season_stats(UCL, athlete_id)
        stats = parse_athlete_season_stats(stats_raw)
    except Exception:
        stats = {}
    return player, stats


def _fetch_comp_stats(client, athlete_id, league):
    """Season stats for one athlete in one non-UCL competition.
    Returns (athlete_id, league, stats dict); stats is {} on failure."""
    try:
        raw = client.athlete_season_stats(league, athlete_id)
        return athlete_id, league, parse_athlete_season_stats(raw)
    except Exception:
        return athlete_id, league, {}


def _refresh_players(client, store, team_competitions=None):
    """Fetch every UCL athlete's profile and season stats, plus
    per-match goal/assist/card involvement and starter records from
    finished matches.

    team_competitions maps a team id to its non-UCL competitions
    (domestic league + cups). Players with at least one UCL
    appearance also get season stats for those competitions, so the
    scout view can show every competition they play in. Returns True
    only when fresh players were stored, so a failed athlete list
    cannot stamp a full refresh that never landed."""
    from .espn import parse_roster_starts

    team_competitions = team_competitions or {}
    try:
        page = client.athletes_page(UCL, page=1, page_size=1000)
    except Exception as exc:
        print(f"  Warning: could not list athletes ({exc}); "
              "keeping the cached players.")
        return False
    if not isinstance(page, dict):
        print("  Warning: athlete list was not an object; "
              "keeping the cached players.")
        return False
    total = page.get("count", 0)
    pages = page.get("pageCount", 1)
    # A corrupt pageCount ("3", 2.5, 10**9) crashed range() or
    # queued a billion page fetches against a free source. The
    # UCL pool is a few thousand athletes at 1000 a page.
    if (isinstance(pages, bool) or not isinstance(pages, int)
            or not 1 <= pages <= 20):
        pages = 1
    athlete_ids = parse_athlete_ids(page)
    for extra_page in _fetch_many(
        "athlete list page",
        lambda page_no: client.athletes_page(
            UCL, page=page_no, page_size=1000
        ),
        range(2, pages + 1),
    ):
        if extra_page:
            athlete_ids.extend(parse_athlete_ids(extra_page))
    # A duplicated page row fetched and stored the same athlete
    # twice; ids are the identity, keep the first sighting.
    athlete_ids = list(dict.fromkeys(
        str(aid) for aid in athlete_ids if aid not in (None, "")))
    print(f"Found {len(athlete_ids)} athletes (of {total} listed).")
    if not athlete_ids:
        print("  Warning: no athletes listed; keeping the cached "
              "players.")
        return False

    players, stats_map = [], {}
    done = 0
    with ThreadPoolExecutor(max_workers=20) as pool:
        for result in pool.map(lambda aid: _fetch_athlete(client, aid), athlete_ids):
            done += 1
            if done % 500 == 0:
                print(f"  ... {done}/{len(athlete_ids)} athletes")
            if result is None:
                continue
            player, stats = result
            players.append(player)
            stats_map[player["espn_id"]] = stats
    if players:
        store.upsert_players(players)
    for espn_id, stats in stats_map.items():
        # An empty stats dict means that fetch failed; storing it
        # would wipe the player's previously cached stats.
        if stats:
            store.upsert_player_stats(espn_id, stats)
    print(f"Stored {len(players)} players with season stats.")

    # Season stats in the player's other competitions (domestic
    # league + cups), for players who actually feature in the UCL.
    if team_competitions:
        extra = []
        for player in players:
            ucl_stats = stats_map.get(player["espn_id"], {})
            if not (ucl_stats.get("appearances") or 0) >= 1:
                continue
            for league in team_competitions.get(player.get("team_id"), []):
                extra.append((player["espn_id"], league))
        print(f"Fetching other-competition stats for {len(extra)} player entries...")
        done = 0
        with ThreadPoolExecutor(max_workers=20) as pool:
            for espn_id, league, comp_stats in pool.map(
                lambda item: _fetch_comp_stats(client, *item),
                extra,
            ):
                done += 1
                if done % 500 == 0:
                    print(f"  ... {done}/{len(extra)} other-competition stats")
                if comp_stats:
                    store.upsert_player_stats(espn_id, comp_stats, league=league)
        print(f"Stored other-competition stats for {done} player entries.")

    finished_matches = [
        dict(r)
        for r in store.conn.execute(
            "SELECT * FROM matches WHERE league = ? AND state = 'post'",
            (UCL,),
        ).fetchall()
    ]
    print(f"Reading goal involvement from {len(finished_matches)} finished matches...")
    fetched = _fetch_many(
        "match summary",
        lambda m: client.match_summary(UCL, m["espn_id"]),
        finished_matches,
    )
    summaries = [
        (match, summary)
        for match, summary in zip(finished_matches, fetched)
        if summary
    ]
    events_recorded = 0
    starts_recorded = 0
    for match, summary in summaries:
        for event in parse_key_events(summary):
            store.record_player_event(
                event["athlete_id"], match["espn_id"], match.get("date"),
                event["event_type"], seq=event.get("seq", 0),
            )
            events_recorded += 1
        for start in parse_roster_starts(summary):
            store.record_player_start(
                start["athlete_id"], match["espn_id"], match.get("date"),
                start["starter"],
            )
            starts_recorded += 1
    store.commit()
    print(f"Recorded {events_recorded} goal/assist/card events.")
    print(f"Recorded {starts_recorded} starter/bench records.")
    return bool(players)


def _refresh_injuries(store):
    """Refresh injury data only (used by refresh and by the
    standalone refresh-injuries command).

    Order: API-Football's `?date=` probe first — the only clean
    UCL-wide source, if its free-plan loophole works — then
    FotMob for every club (only when UCL_ENABLE_FOTMOB=1: its
    terms ban automated retrieval, so it is off by default and
    respecting its bot block was never the same as having
    permission), then FPL for the Premier League
    clubs (it has exact return dates and chance-of-playing
    percentages). ESPN's injury endpoints return empty lists
    even for teams with known injuries, so they are not called.
    The /sidelined return-date enrichment stays off while on
    the free plan. A source that fails leaves the previous data
    in place and is logged; the refresh never crashes over it.
    Returns True only when a source actually stored matched
    injury rows, so callers stamp last_injuries_refresh honestly
    instead of claiming fresh injury data that never landed."""
    import os

    from .api_football import ApiFootballClient, ApiFootballError
    from .fotmob import FotMobClient, FotMobError
    from .fpl import FplClient
    from .injuries import (
        probe_api_football_date,
        refresh_api_football_injuries,
        refresh_fotmob_injuries,
        refresh_fpl_injuries,
    )

    if os.environ.get("API_FOOTBALL_KEY"):
        client = ApiFootballClient()
        probe = None
        try:
            probe = probe_api_football_date(store, client)
        except ApiFootballError as exc:
            print(f"  API-Football date probe failed ({exc}); "
                  "trying the season-scoped call.")
        if probe is not None:
            if probe["probe"] == "ok":
                print(f"  API-Football injuries (?date= probe): "
                      f"{probe['matched']} players "
                      f"({probe['out']} out, {probe['doubt']} doubtful).")
                # The clean source worked for every club — nothing
                # else is needed.
                return probe["matched"] > 0
            if probe["probe"] == "plan_error":
                print("  API-Football ?date= probe refused by the free "
                      "plan; falling through to the other sources.")
            else:
                print("  API-Football ?date= probe returned no injuries; "
                      "falling through to the other sources.")
            try:
                summary = refresh_api_football_injuries(
                    store, client, enrich_return_dates=False
                )
            except ApiFootballError as exc:
                print(f"  API-Football: {exc} — no injury data "
                      "from this source.")
            else:
                print(f"  API-Football injuries (season-scoped): "
                      f"{summary['matched']} players "
                      f"({summary['out']} out, "
                      f"{summary['doubt']} doubtful).")
                if summary["matched"] > 0:
                    return True
                print("  API-Football matched nobody — "
                      "trying the other sources.")
    else:
        print("  API-Football: no key set — injury data skipped "
              "(set API_FOOTBALL_KEY to enable it).")
    landed = False
    from .injury_health import (
        clear_fotmob_block, fotmob_cooldown_until, injury_health,
        is_block_error, record_fotmob_block,
    )
    cooldown = fotmob_cooldown_until(store)
    summary = None
    if os.environ.get("UCL_ENABLE_FOTMOB") != "1":
        print("  FotMob: skipped — its terms ban automated "
              "retrieval, so it only runs with UCL_ENABLE_FOTMOB=1 "
              "set by someone who has permission. Non-Premier-"
              "League availability stays unknown without it.")
    elif cooldown:
        # Respect the bot block instead of hammering it daily;
        # the source is retried automatically once this expires.
        print(f"::warning::FotMob bot-blocked — in cooldown until "
              f"{cooldown.isoformat()}, keeping previous data.")
    else:
        try:
            summary = refresh_fotmob_injuries(store, FotMobClient())
            if summary.get("matched"):
                clear_fotmob_block(store)
        except FotMobError as exc:
            print(f"  FotMob: injury fetch failed ({exc}) — "
                  "keeping previous data.")
            if is_block_error(exc):
                until = record_fotmob_block(store, exc)
                print(f"::warning::FotMob blocked the request; "
                      f"cooling down until {until.isoformat()} "
                      "instead of retrying into the wall.")
            summary = None
    if summary is not None:
        if summary.get("suspicious_empty"):
            print("  FotMob listed no unavailable players at all — "
                  "keeping the previous injury data.")
        else:
            print(f"  FotMob injuries: {summary['matched']} players "
                  f"({summary['out']} out, {summary['doubt']} doubtful) "
                  f"across {summary['covered_teams']} clubs.")
            if summary["unmatched"]:
                names = ", ".join(
                    u["name"] for u in summary["unmatched"][:5]
                )
                print(f"    Unmatched (not in the cache): {names}")
            if summary["failed_teams"]:
                print("    FotMob clubs that failed: "
                      + ", ".join(summary["failed_teams"]))
            landed = summary["matched"] > 0
    try:
        fpl_summary = refresh_fpl_injuries(store, FplClient())
    except Exception as exc:
        print(f"  FPL: injury fetch failed ({exc}) — "
              "keeping previous data.")
        fpl_summary = None
    if fpl_summary is not None:
        print(f"  FPL: {fpl_summary['matched']} injured/doubtful "
              f"Premier League players ({fpl_summary['out']} out, "
              f"{fpl_summary['doubt']} doubtful).")
        landed = landed or fpl_summary["matched"] > 0
    for alert in injury_health(store)["alerts"]:
        print(f"::warning::{alert}")
    if not landed:
        print("  Warning: no injury source stored any matched "
              "players — keeping the previous injury data and its "
              "timestamp. (On a cold cache this usually means the "
              "players have not been fetched yet.)")
    return landed


def _refresh_domestic(client, store, ucl_teams):
    """Fetch every UCL club's domestic league (teams + standings) and
    that club's domestic schedule, so league form is available for
    every club, not just the big-seven leagues."""
    leagues = list(espn_mod.DOMESTIC_LEAGUES)
    team_to_league = {}

    def _fetch_league(league):
        try:
            raw = client.teams(league)
        except Exception as exc:
            print(f"  Warning: could not fetch {league} ({exc}); skipping.")
            return None
        league_teams = [
            parse_team(t["team"])
            for t in raw["sports"][0]["leagues"][0]["teams"]
        ]
        entries = []
        try:
            standings_raw = client.standings(league)
            for group in standings_raw.get("children", []):
                for entry in group.get("standings", {}).get("entries", []):
                    entries.append(parse_standings_entry(entry))
        except Exception:
            pass  # some smaller leagues have no standings endpoint
        return league, league_teams, entries

    with ThreadPoolExecutor(max_workers=12) as pool:
        league_results = list(pool.map(_fetch_league, leagues))
    for result in league_results:
        if result is None:
            continue
        league, league_teams, entries = result
        store.upsert_teams(league_teams, league)
        if entries:
            store.upsert_standings(entries, league)
        for team in league_teams:
            team_to_league.setdefault(team["espn_id"], league)

    # Only clubs whose domestic league was found get a schedule fetch.
    wanted = [
        (team, team_to_league[team["espn_id"]])
        for team in ucl_teams
        if team["espn_id"] in team_to_league
    ]
    schedules = _fetch_many(
        "club schedule",
        lambda item: client.team_schedule(item[1], item[0]["espn_id"]),
        wanted,
    )
    matches, seen = [], set()
    for (team, league), schedule in zip(wanted, schedules):
        _collect_matches([schedule], league, matches, seen)
    if matches:
        store.upsert_matches(matches)
    missing = [t["name"] for t in ucl_teams if t["espn_id"] not in team_to_league]
    print(
        f"Domestic leagues: {len(wanted)} UCL clubs mapped, "
        f"{len(matches)} domestic matches."
    )
    if missing:
        print(f"  No domestic league found for: {', '.join(missing)}")
    return team_to_league


def cmd_refresh(args):
    client = EspnClient()
    store = Store()
    try:
        teams, entries, matches, league_landed = _refresh_league(
            client, store, UCL, seasons=(SEASON, SEASON - 1, SEASON - 2)
        )
        team_to_league = _refresh_domestic(client, store, teams)
        team_to_cups = _refresh_cups(client, store, teams)
        # Every non-UCL competition each club plays in, for
        # all-competition player stats.
        team_competitions = {}
        for team in teams:
            comps = []
            if team["espn_id"] in team_to_league:
                comps.append(team_to_league[team["espn_id"]])
            comps.extend(team_to_cups.get(team["espn_id"], []))
            if comps:
                team_competitions[team["espn_id"]] = comps
        print(f"Refreshed {len(teams)} UCL teams, {len(entries)} standings rows, "
              f"{len(matches)} matches.")
        players_landed = False
        if args.full:
            # Players before injuries: injury records are matched
            # onto cached players by name, so on a cold cache
            # (a fresh Actions runner with no restored database)
            # refreshing injuries first matches nobody, stores
            # nothing, and the publish guard then blocks the whole
            # dashboard update. That ordering froze the published
            # data at 29 Nov 2026 even after the timestamp fix.
            players_landed = bool(
                _refresh_players(client, store, team_competitions))
        if _refresh_injuries(store):
            # Stamp only when injury rows actually landed. The
            # export and the dashboard show this timestamp, so a
            # failed injury feed must keep its old, honest age
            # rather than looking fresh.
            store.set_meta(
                "last_injuries_refresh",
                datetime.now(timezone.utc).isoformat(),
            )
        # Stamp completion last, after every step above has run,
        # so generated_at never claims a refresh that then failed.
        # And only when fresh league data actually landed: the
        # cached fallbacks keep the app working through an ESPN
        # outage, but stamping them fresh re-labelled a stale
        # table and XI as new data and waved them through the
        # export's 48h guard. The old stamp keeps its honest age
        # and the export refuses until a refresh lands.
        now = datetime.now(timezone.utc).isoformat()
        if league_landed:
            store.set_meta("last_refresh", now)
            if args.full and players_landed:
                store.set_meta("last_full_refresh", now)
            elif args.full:
                print("  Warning: players did not land; "
                      "last_full_refresh keeps its old value.")
        else:
            print("  Warning: fresh UCL data did not land; "
                  "last_refresh keeps its old value so the stale "
                  "cache stays labelled stale.")
        print(f"Cache: {store.db_path}")
    finally:
        store.close()
    # A refresh that landed nothing is a failure the workflow
    # should see, not a green run serving old data.
    return 0 if league_landed else 1


def cmd_refresh_injuries(args):
    """Injuries only, without re-fetching teams, matches or
    players — injuries change slowly, so this is the daily job."""
    store = Store()
    try:
        if _refresh_injuries(store):
            store.set_meta(
                "last_injuries_refresh",
                datetime.now(timezone.utc).isoformat(),
            )
        print(f"Cache: {store.db_path}")
    finally:
        store.close()
    return 0


def resolve_player(store, query):
    """Return the single player matching a name query, or raise
    LookupError with a helpful message."""
    matches = store.find_player(query)
    if not matches:
        raise LookupError(f"No player matches '{query}'.")
    exact = [p for p in matches if p["name"].lower() == query.lower()]
    if len(exact) == 1:
        return exact[0]
    if len(matches) == 1:
        return matches[0]
    names = ", ".join(
        f"{p['name']} ({(store.get_team(p['team_id']) or {}).get('name', '?')})"
        for p in matches[:10]
    )
    raise LookupError(f"Ambiguous — matches several players: {names}")


def format_player_report(store, query):
    from .models import PlayerSeasonStats
    from .points import fantasy_points
    from .project import uefa_position

    player = resolve_player(store, query)
    stats_raw = store.player_stats(player["espn_id"]) or {}
    stats = PlayerSeasonStats(espn_id=player["espn_id"], **{
        k: v for k, v in stats_raw.items()
        if k in PlayerSeasonStats.__dataclass_fields__
    })
    team = store.get_team(player["team_id"]) if player.get("team_id") else None
    team_name = team["name"] if team else "Unknown club"

    lines = [
        f"{player['name']} — {player.get('position_name') or player.get('position') or '?'}"
        f" · {team_name}",
    ]
    if _whole(player.get("age")) not in ("?", 0):
        lines[0] += f" · age {_whole(player['age'])}"
    if _whole(player.get("jersey")) not in ("?", 0):
        lines[0] += f" · #{_whole(player['jersey'])}"

    from .elimination import team_status

    if player.get("team_id"):
        _status, detail = team_status(store, player["team_id"])
        if _status == "eliminated":
            lines.append(f"Note: {team_name} are out of the competition ({detail}).")
    lines.append("")
    lines.append(
        f"UCL this season: {_whole(stats.appearances)} apps "
        f"({_whole(stats.starts)} starts), {_whole(stats.minutes)} mins"
    )
    lines.append(
        f"Attacking: {_whole(stats.goals)} goals, {_whole(stats.assists)} assists, "
        f"{_whole(stats.shots)} shots ({_whole(stats.shots_on_target)} on target), "
        f"{_whole(stats.big_chances_created)} big chances created"
    )
    lines.append(
        f"Other: {_whole(stats.recoveries)} recoveries, "
        f"{_whole(stats.yellow_cards)} yellow, {_whole(stats.red_cards)} red"
    )
    per90 = stats.per_90
    if per90:
        lines.append(
            f"Per 90: {per90['goals']:.2f} goals, {per90['assists']:.2f} assists, "
            f"{per90['shots']:.2f} shots, {per90['shots_on_target']:.2f} on target"
        )
    total_points, breakdown = fantasy_points(stats_raw, uefa_position(player))
    if total_points:
        parts = ", ".join(f"{v:+g} {k}" for k, v in breakdown.items())
        lines.append(
            f"Estimated fantasy points (UCL, this season): "
            f"{total_points:g} ({parts})")

    lines.append("")
    lines.append(format_scout_player(store, player))

    events = store.player_events(player["espn_id"])
    recent = events[-5:][::-1]
    lines.append("")
    lines.append("Recent UCL goal involvement:")
    if not recent:
        lines.append("  (no goals or assists recorded yet)")
    for event in recent:
        match = store.get_match(event["match_id"])
        if match:
            if canonical_id(player["team_id"]) is not None and canonical_id(match["home_id"]) == canonical_id(player["team_id"]):
                opponent = match["away_name"]
                venue = "home"
            elif canonical_id(player["team_id"]) is not None and canonical_id(match["away_id"]) == canonical_id(player["team_id"]):
                opponent = match["home_name"]
                venue = "away"
            else:
                # Neither side is his club (a stale team_id after
                # a move): the old else labelled him away at a
                # fixture he was not in.
                opponent = f"{match['home_name']} v {match['away_name']}"
                venue = "club not in this match"
            home_score = _whole(match.get("home_score"))
            away_score = _whole(match.get("away_score"))
            scoreline = (
                f"{home_score}-{away_score}"
                if "?" not in (home_score, away_score) else "vs"
            )
            lines.append(
                f"  {_format_date(event.get('date'))}  "
                f"{event['event_type']} vs {opponent} ({venue}, {scoreline})"
            )
        else:
            lines.append(f"  {_format_date(event.get('date'))}  {event['event_type']}")
    return "\n".join(lines)


def _league_display_name(slug):
    names = {"uefa.champions": "Champions League"}
    names.update(espn_mod.DOMESTIC_LEAGUES)
    names.update(espn_mod.CUP_LEAGUES)
    return names.get(slug, slug)


def format_scout_player(store, player):
    """Scout view for one player: all-competition stats, rotation
    risk, discipline, availability, fixture difficulty, clean-sheet
    probability and value. Shared by `ucl player` and `ucl scout`."""
    from .scout import (
        all_comp_summary,
        availability,
        discipline,
        fantasy_price,
        fixture_difficulty,
        rotation_risk,
    )

    espn_id = player["espn_id"]
    summary = all_comp_summary(store, espn_id)
    lines = ["Scout — all competitions:"]
    if not summary["per_league"]:
        lines.append("  (no stats in the cache yet — run a full refresh)")
        return "\n".join(lines)
    order = ["uefa.champions"] + sorted(
        slug for slug in summary["per_league"] if slug != "uefa.champions"
    )
    for slug in order:
        s = summary["per_league"][slug]
        lines.append(
            f"  {_league_display_name(slug)}: {_whole(s.get('appearances'))} apps "
            f"({_whole(s.get('starts'))} starts), {_whole(s.get('minutes'))} mins, "
            f"{_whole(s.get('goals'))} goals, {_whole(s.get('assists'))} assists"
        )
    combined = summary["combined"]
    lines.append(
        f"  All competitions: {_whole(combined.get('appearances'))} apps "
        f"({_whole(combined.get('starts'))} starts), {_whole(combined.get('minutes'))} mins, "
        f"{_whole(combined.get('goals'))} goals, {_whole(combined.get('assists'))} assists"
    )

    risk, risk_detail = rotation_risk(store, espn_id)
    lines.append(f"Rotation risk: {risk} — {risk_detail}")
    disc = discipline(store, espn_id)
    lines.append(
        f"Discipline: {disc['yellow_cards']} yellow, {disc['red_cards']} red "
        f"— {disc['risk']}"
    )
    status, status_detail = availability(store, espn_id)
    lines.append(f"Availability: {status} — {status_detail}")
    fixtures = fixture_difficulty(store, player.get("team_id"), count=3)
    if fixtures:
        parts = []
        for fixture in fixtures:
            venue = "home to" if fixture["home"] else "away at"
            parts.append(
                f"{venue} {fixture['opponent']} ({fixture['rating'].title()})"
            )
        lines.append("Next 3 fixtures: " + ", ".join(parts))
    from .project import uefa_position

    position = uefa_position(player)
    if position in ("G", "D") and fixtures:
        from .project import clean_sheet_probability

        fixture = fixtures[0]
        prob = clean_sheet_probability(
            store, player.get("team_id"), fixture["opponent_id"], fixture["home"]
        )
        lines.append(
            f"Clean-sheet probability: {prob:.0%} "
            f"(next fixture, vs {fixture['opponent']})"
        )
    price, value = fantasy_price(store, espn_id)
    if price is None:
        lines.append(
            "Value: fantasy price not available — UEFA does not publish "
            "fantasy prices through an API, so points per cost cannot be shown"
        )
    else:
        lines.append(f"Value: €{price:.1f}m — {value:.2f} points per €m")
    return "\n".join(lines)


def format_scout_team(store, team):
    """Scout view for one team: all-competition form, cup results
    and fixture difficulty."""
    from .scout import fixture_difficulty

    team_id = team["espn_id"]
    lines = [f"Scout — {team['name']}, all competitions:"]
    all_matches = store.matches_for_team(team_id, finished_only=True)
    lines.append(f"All competitions form (last 5): {form_string(all_matches, team_id)}")
    cups = []
    for slug, name in espn_mod.CUP_LEAGUES.items():
        cup_matches = store.matches_for_team(
            team_id, league=slug, finished_only=True
        )
        if cup_matches:
            cups.append((name, cup_matches))
    for name, cup_matches in cups:
        lines.append(f"{name}: form {form_string(cup_matches, team_id)} "
                     f"({len(cup_matches)} played)")
    if not cups:
        lines.append("No domestic cup matches in the cache yet.")
    fixtures = fixture_difficulty(store, team_id, count=3)
    if fixtures:
        parts = []
        for fixture in fixtures:
            venue = "home to" if fixture["home"] else "away at"
            parts.append(
                f"{venue} {fixture['opponent']} ({fixture['rating'].title()})"
            )
        lines.append("Next 3 UCL fixtures: " + ", ".join(parts))
    return "\n".join(lines)


def format_scout(store, query):
    """Scout view for a player or a team, by name."""
    matches = store.find_player(query)
    if matches:
        player = resolve_player(store, query)
        team = store.get_team(player["team_id"]) if player.get("team_id") else None
        team_name = team["name"] if team else "Unknown club"
        header = (
            f"{player['name']} — {player.get('position_name') or player.get('position') or '?'}"
            f" · {team_name}"
        )
        return header + "\n\n" + format_scout_player(store, player)
    team = resolve_team(store, query)
    return format_scout_team(store, team)


def format_xi(store, formation="4-3-3", gameweek=0):
    """Best XI for one gameweek, grouped by line with a reason per
    pick and the captain marked."""
    from .xi import best_xi

    xi = best_xi(store, formation=formation, gameweek=gameweek)
    if xi is None:
        return f"No gameweek {gameweek + 1} in the fixture list yet."
    if xi["short"]:
        return (
            f"Best XI — {xi['label']} — {xi['formation']}\n"
            "Not enough players with fixtures to fill an XI."
        )
    lines = [
        f"Best XI — {xi['label']} — {xi['formation']}",
        f"Projected {xi['total_points']:.2f} pts "
        f"({xi['total_points_no_captain']:.2f} pts before the captain's double)",
        f"Captain: {xi['captain']} (C)",
        "",
    ]
    caps = xi.get("captains") or {}
    for day, label in (("tue", "Tue"), ("wed", "Wed")):
        cap = caps.get(day)
        if cap:
            lines.append(
                f"Best {label} captain: {cap['player']} "
                f"({cap['expected_points']:.2f} pts)"
            )
    if any(caps.get(day) for day in ("tue", "wed")):
        lines.append("")
    labels = {"G": "GK", "D": "DEF", "M": "MID", "F": "FWD"}
    for pos in ("G", "D", "M", "F"):
        slots = [s for s in xi["players"] if s["position"] == pos]
        for slot in slots:
            mark = " (C)" if slot["captain"] else ""
            lines.append(
                f"{labels[pos]}: {slot['player']['name']}{mark} "
                f"({slot['team_name']}) — {slot['expected_points']:.2f} pts — "
                f"{slot['reason']}"
            )
    return "\n".join(lines)


def format_upcoming_xi(store, formation="4-3-3", count=3):
    """Best XI for each of the next `count` gameweeks."""
    from .xi import gameweek_clusters

    clusters = gameweek_clusters(store, count=count)
    if not clusters:
        return "No upcoming fixtures in the cache."
    sections = []
    for i in range(len(clusters)):
        sections.append(format_xi(store, formation=formation, gameweek=i))
    return "\n\n".join(sections)


def format_h2h(store, team_a_query, team_b_query):
    from .form import head_to_head

    team_a = resolve_team(store, team_a_query)
    team_b = resolve_team(store, team_b_query)
    matches = store.matches_for_team(team_a["espn_id"], league=UCL)
    meetings = head_to_head(matches, team_a["espn_id"], team_b["espn_id"])
    lines = [f"{team_a['name']} vs {team_b['name']} — head to head"]
    if not meetings:
        lines.append("No past meetings in the cached data.")
        return "\n".join(lines)
    wins_a = sum(1 for m in meetings
                 if canonical_id(m["winner_id"]) is not None and canonical_id(m["winner_id"]) == canonical_id(team_a["espn_id"]))
    wins_b = sum(1 for m in meetings
                 if canonical_id(m["winner_id"]) is not None and canonical_id(m["winner_id"]) == canonical_id(team_b["espn_id"]))
    # A draw is no winner, not "not a win for either": a corrupt
    # winner id counted as a draw. Goals are by club id, not by
    # name — a renamed club (Real Madrid CF in an old cache row)
    # scored the other side's goals.
    draws = sum(1 for m in meetings if not m["winner_id"])

    def _goals(team):
        total = 0
        for m in meetings:
            if canonical_id(team["espn_id"]) is not None and canonical_id(m.get("home_id")) == canonical_id(team["espn_id"]):
                total += m["home_score"]
            elif canonical_id(team["espn_id"]) is not None and canonical_id(m.get("away_id")) == canonical_id(team["espn_id"]):
                total += m["away_score"]
        return total

    goals_a = _goals(team_a)
    goals_b = _goals(team_b)
    lines.append(
        f"{len(meetings)} meetings: {team_a['name']} {wins_a}W, "
        f"{draws}D, {team_b['name']} {wins_b}W "
        f"(goals {goals_a}-{goals_b})"
    )
    lines.append("")
    for meeting in meetings[::-1]:
        lines.append(
            f"  {_format_date(meeting['date'])}  {meeting['home_name']} "
            f"{meeting['home_score']}-{meeting['away_score']} "
            f"{meeting['away_name']}"
        )
    return "\n".join(lines)


def format_project(store, limit=20):
    from .project import rank_players

    ranked = rank_players(store, limit=limit)
    if not ranked:
        return "No projections available — run 'python run.py refresh --full' first."
    fixture_date = ranked[0]["fixture"]["date"] if ranked[0]["fixture"] else None
    lines = ["Projected points — next UCL gameweek"]
    if fixture_date:
        lines[0] += f" (from {_format_date(fixture_date)})"
    lines.append(
        f"{'#':>2}  {'Player':<22} {'Pos':>3}  {'Team':<18} "
        f"{'Fixture':<28} {'xPts':>5}"
    )
    for i, entry in enumerate(ranked, start=1):
        player = entry["player"]
        fixture = entry["fixture"]
        if fixture is None:
            fixture_text = "-"
        elif canonical_id(player.get("team_id")) is not None and canonical_id(fixture["home_id"]) == canonical_id(player.get("team_id")):
            fixture_text = f"vs {fixture['away_name']} (H)"
        else:
            fixture_text = f"at {fixture['home_name']} (A)"
        mark = " [DOUBT]" if entry.get("injury_status") == "DOUBT" else ""
        lines.append(
            f"{i:>2}  {player['name']:<22} {player.get('position') or '?':>3}  "
            f"{entry['team_name']:<18} {fixture_text:<28} "
            f"{entry['expected_points']:>5.2f}{mark}"
        )
    return "\n".join(lines)


def format_watch(store, limit=10):
    from .picks import watch_list

    picks = watch_list(store, limit=limit)
    if not picks:
        return "No players to watch — run 'python run.py refresh --full' first."
    lines = ["Players to watch this week"]
    for i, pick in enumerate(picks, start=1):
        player = pick["player"]
        mark = " [DOUBT]" if pick.get("injury_status") == "DOUBT" else ""
        lines.append(
            f"{i:>2}. {player['name']}{mark} ({pick['team_name']}) — "
            f"{pick['expected_points']:.2f} pts projected — {pick['reason']}"
        )
    return "\n".join(lines)


def cmd_export(args):
    from .export import ExportError, export_payload

    store = Store()
    try:
        repo_root = Path(__file__).resolve().parents[2]
        output = Path(args.output) if args.output else repo_root / "docs" / "data.json"
        try:
            path, payload = export_payload(store, output)
        except ExportError as exc:
            print(f"Export refused: {exc}")
            return 1
        print(f"Wrote {path} ({len(payload['table'])} teams, "
              f"{len(payload['watch'])} watch, "
              f"{len(payload['projections'])} projections)")
    finally:
        store.close()
    return 0


def cmd_status(args):
    from .elimination import league_phase_complete, team_status

    store = Store()
    _warn_if_stale(store)
    try:
        rows = store.standings(UCL)
        if not rows:
            print("No cached data. Run 'python run.py refresh' first.")
            return 1
        print(
            "League phase complete"
            if league_phase_complete(store)
            else "League phase in progress — nobody is out yet"
        )
        groups = {"round of 16": [], "knockout play-offs": [], "elimination zone": [], "eliminated": []}
        for row in rows:
            status, detail = team_status(store, row["espn_id"])
            if status == "eliminated":
                groups["eliminated"].append((row, detail))
            elif "elimination zone" in detail:
                groups["elimination zone"].append((row, detail))
            elif "round of 16" in detail:
                groups["round of 16"].append((row, detail))
            else:
                groups["knockout play-offs"].append((row, detail))
        for heading in ("round of 16", "knockout play-offs", "elimination zone", "eliminated"):
            entries = groups[heading]
            print(f"\n{heading.title()} ({len(entries)}):")
            for row, detail in entries:
                print(f"  #{row['rank']:>2}  {row['name']} — {row['points']} pts")
    finally:
        store.close()
    return 0


def cmd_project(args):
    store = Store()
    _warn_if_stale(store)
    try:
        print(format_project(store, limit=args.limit))
    finally:
        store.close()
    return 0


def cmd_watch(args):
    store = Store()
    _warn_if_stale(store)
    try:
        print(format_watch(store, limit=args.limit))
    finally:
        store.close()
    return 0


def cmd_h2h(args):
    store = Store()
    _warn_if_stale(store)
    try:
        print(format_h2h(store, args.team_a, args.team_b))
    except LookupError as exc:
        print(str(exc))
        return 1
    finally:
        store.close()
    return 0


def cmd_player(args):
    store = Store()
    _warn_if_stale(store)
    try:
        print(format_player_report(store, args.query))
    except LookupError as exc:
        print(str(exc))
        return 1
    finally:
        store.close()
    return 0


def cmd_scout(args):
    store = Store()
    _warn_if_stale(store)
    try:
        print(format_scout(store, args.query))
    except LookupError as exc:
        print(str(exc))
        return 1
    finally:
        store.close()
    return 0


def cmd_xi(args):
    from .xi import FORMATIONS, canonical_formation, gameweek_clusters

    args.formation = canonical_formation(args.formation) or args.formation
    if args.formation not in FORMATIONS:
        print(
            f"Unknown formation '{args.formation}'. "
            f"Choose from: {', '.join(FORMATIONS)}"
        )
        return 1
    store = Store()
    _warn_if_stale(store)
    try:
        if args.upcoming:
            print(format_upcoming_xi(store, formation=args.formation))
            return 0
        clusters = gameweek_clusters(store)
        if not clusters:
            print("No upcoming fixtures in the cache.")
            return 1
        if args.matchday is None:
            gameweek = 0
        else:
            gameweek = None
            for i, cluster in enumerate(clusters):
                if cluster.get("matchday") == args.matchday:
                    gameweek = i
                    break
            if gameweek is None:
                print(
                    f"No Matchday {args.matchday} in the fixture list. "
                    f"Next up: {clusters[0]['label']}."
                )
                return 1
        print(format_xi(store, formation=args.formation, gameweek=gameweek))
    finally:
        store.close()
    return 0


def _format_date(iso_date):
    if not isinstance(iso_date, str) or not iso_date:
        return "?"
    try:
        return datetime.fromisoformat(
            iso_date.replace("Z", "+00:00")).strftime("%a %d %b %Y")
    except ValueError:
        # An unreadable date is unknown, not a date: echoing the
        # first ten characters printed "2027-13-99" as if real.
        return "?"


def _match_line(match, focus_id=None):
    date = _format_date(match.get("date"))
    home = match["home_name"]
    away = match["away_name"]
    home_score = _whole(match.get("home_score"))
    away_score = _whole(match.get("away_score"))
    if "?" not in (home_score, away_score):
        scoreline = f"{home_score}-{away_score}"
    else:
        # One score without the other printed "2-None"; a
        # boolean/fractional score printed as a result.
        scoreline = "vs"
    return f"{date}  {home} {scoreline} {away}"


def resolve_team(store, query):
    """Return the single team matching a name/abbreviation query, or
    raise LookupError with a helpful message."""
    matches = store.find_team(query)
    if not matches:
        raise LookupError(f"No team matches '{query}'.")
    exact = [t for t in matches if t["name"].lower() == query.lower()
             or (t.get("abbreviation") or "").lower() == query.lower()]
    if len(exact) == 1:
        return exact[0]
    if len(matches) == 1:
        return matches[0]
    names = ", ".join(t["name"] for t in matches)
    raise LookupError(f"Ambiguous — matches several teams: {names}")


def format_team_report(store, query):
    team = resolve_team(store, query)
    team_id = team["espn_id"]
    lines = [f"{team['name']} ({team.get('abbreviation') or ''})"]

    from .elimination import team_status

    status, detail = team_status(store, team_id)
    lines.append(f"Status: {status} — {detail}")

    standings = {row["espn_id"]: row for row in store.standings(UCL)}
    row = standings.get(team_id)
    if row:
        lines.append(
            f"UCL league phase: #{row['rank']} — {row['points']} pts "
            f"({row['wins']}W {row['draws']}D {row['losses']}L, "
            f"GD {row['goal_difference']:+d})"
        )

    matches = store.matches_for_team(team_id, league=UCL, finished_only=True)
    lines.append(f"UCL form (last 5): {form_string(matches, team_id)}")

    domestic = [lg for lg in store.leagues_for_team(team_id) if lg != UCL]
    for league in domestic:
        league_name = espn_mod.DOMESTIC_LEAGUES.get(league, league)
        drows = {r["espn_id"]: r for r in store.standings(league)}
        drow = drows.get(team_id)
        dmatches = store.matches_for_team(
            team_id, league=league, finished_only=True
        )
        dform = form_string(dmatches, team_id)
        if drow:
            lines.append(
                f"{league_name}: #{drow['rank']} — {drow['points']} pts "
                f"({drow['wins']}W {drow['draws']}D {drow['losses']}L), "
                f"form {dform}"
            )
        else:
            lines.append(f"{league_name}: form {dform}")

    # Domestic cups: results and form per cup the team plays in.
    for slug, name in espn_mod.CUP_LEAGUES.items():
        cup_matches = store.matches_for_team(
            team_id, league=slug, finished_only=True
        )
        if cup_matches:
            lines.append(
                f"{name}: form {form_string(cup_matches, team_id)} "
                f"({len(cup_matches)} played)"
            )
    all_matches = store.matches_for_team(team_id, finished_only=True)
    lines.append(
        f"All competitions form (last 5): {form_string(all_matches, team_id)}"
    )

    lines.append("")
    lines.append("Recent results:")
    for match in matches[-5:][::-1]:
        lines.append("  " + _match_line(match))
    if not matches:
        lines.append("  (none yet)")

    upcoming = [
        m for m in store.matches_for_team(team_id, league=UCL)
        if m.get("state") in (None, "pre")
    ]
    # Undated last: "" sorted first, so an undated fixture
    # headed the upcoming list ahead of dated ones.
    upcoming.sort(key=lambda m: (not m.get("date"),
                                 str(m.get("date") or "")))
    lines.append("")
    lines.append("Upcoming fixtures:")
    for match in upcoming[:5]:
        lines.append("  " + _match_line(match))
    if not upcoming:
        lines.append("  (none scheduled)")

    lines.append("")
    from .scout import fixture_difficulty

    fixtures = fixture_difficulty(store, team_id, count=3)
    if fixtures:
        parts = []
        for fixture in fixtures:
            venue = "home to" if fixture["home"] else "away at"
            parts.append(
                f"{venue} {fixture['opponent']} ({fixture['rating'].title()})"
            )
        lines.append("Next 3 UCL fixtures: " + ", ".join(parts))
    return "\n".join(lines)


def format_fixtures(store, team=None, limit=10):
    if team:
        resolved = resolve_team(store, team)
        matches = [
            m for m in store.matches_for_team(resolved["espn_id"], league=UCL)
            if m.get("state") in (None, "pre")
        ]
        matches.sort(key=lambda m: (not m.get("date"),
                                    str(m.get("date") or "")))
        title = f"Upcoming fixtures — {resolved['name']}"
    else:
        matches = store.upcoming_fixtures(league=UCL, limit=limit)
        title = "Upcoming UCL fixtures"
    lines = [title]
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or limit <= 0:
        # matches[:-1] silently dropped the last fixture and
        # limit=0 printed a bare title over scheduled fixtures.
        if matches:
            lines.append(
                f"  (no fixtures shown — limit {limit!r} is not "
                "a positive whole number)")
        else:
            lines.append("  (none scheduled)")
        return "\n".join(lines)
    for match in matches[:limit]:
        lines.append("  " + _match_line(match))
    if not matches:
        lines.append("  (none scheduled)")
    return "\n".join(lines)


def cmd_team(args):
    store = Store()
    _warn_if_stale(store)
    try:
        print(format_team_report(store, args.query))
    except LookupError as exc:
        print(str(exc))
        return 1
    finally:
        store.close()
    return 0


def cmd_fixtures(args):
    store = Store()
    _warn_if_stale(store)
    try:
        print(format_fixtures(store, team=args.team, limit=args.limit))
    except LookupError as exc:
        print(str(exc))
        return 1
    finally:
        store.close()
    return 0


def cmd_table(args):
    from .elimination import zone_label

    store = Store()
    _warn_if_stale(store)
    try:
        rows = store.standings(UCL)
        if not rows:
            print("No cached data. Run 'python run.py refresh' first.")
            return 1
        print(f"{'#':>2}  {'Team':<22} {'P':>2} {'W':>2} {'D':>2} {'L':>2} "
              f"{'GF':>3} {'GA':>3} {'GD':>3} {'Pts':>3}  Form   Status")
        for row in rows:
            matches = store.matches_for_team(
                row["espn_id"], league=UCL, finished_only=True
            )
            form = form_string(matches, row["espn_id"])
            gd = row["goal_difference"]
            gd_text = f"+{gd}" if gd is not None and gd > 0 else str(gd)
            status = zone_label(store, row["espn_id"])
            print(
                f"{row['rank']:>2}  {row['name']:<22} {row['played']:>2} "
                f"{row['wins']:>2} {row['draws']:>2} {row['losses']:>2} "
                f"{row['goals_for']:>3} {row['goals_against']:>3} "
                f"{gd_text:>3} {row['points']:>3}  {form:<5}  {status}"
            )
        refreshed = store.get_meta("last_refresh")
        if refreshed:
            print(f"\nData as of {refreshed} (run 'refresh' to update).")
    finally:
        store.close()
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ucl",
        description="Champions League Analytics — check UCL teams, players "
        "and form, and project fantasy points.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    refresh = sub.add_parser("refresh", help="Fetch the latest data into the local cache.")
    refresh.add_argument("--full", action="store_true",
                         help="Also re-fetch player stats (slower).")
    refresh.set_defaults(func=cmd_refresh)

    refresh_injuries = sub.add_parser(
        "refresh-injuries",
        help="Refresh injury data only (API-Football probe, FotMob, FPL).")
    refresh_injuries.set_defaults(func=cmd_refresh_injuries)

    table = sub.add_parser("table", help="Show the UCL league-phase table.")
    table.set_defaults(func=cmd_table)

    team = sub.add_parser("team", help="Show a team's UCL form, results and fixtures.")
    team.add_argument("query", help="Team name or abbreviation, e.g. 'Real Madrid' or 'RMA'.")
    team.set_defaults(func=cmd_team)

    fixtures = sub.add_parser("fixtures", help="List upcoming UCL fixtures.")
    fixtures.add_argument("--team", help="Only fixtures for this team.")
    fixtures.add_argument("--limit", type=int, default=10, help="How many to show.")
    fixtures.set_defaults(func=cmd_fixtures)

    player = sub.add_parser("player", help="Show a player's UCL stats and recent form.")
    player.add_argument("query", help="Player name, e.g. 'Mbappe' or 'Jude Bellingham'.")
    player.set_defaults(func=cmd_player)

    h2h = sub.add_parser("h2h", help="Show head-to-head meetings between two teams.")
    h2h.add_argument("team_a", help="First team name or abbreviation.")
    h2h.add_argument("team_b", help="Second team name or abbreviation.")
    h2h.set_defaults(func=cmd_h2h)

    project = sub.add_parser("project", help="Projected fantasy points for the next gameweek.")
    project.add_argument("--limit", type=int, default=20, help="How many players to show.")
    project.set_defaults(func=cmd_project)

    xi = sub.add_parser("xi", help="Best starting XI for a gameweek, in a chosen formation.")
    xi.add_argument("--formation", default="4-3-3",
                    help="Formation, e.g. 4-3-3, 4-4-2, 3-5-2, 4-2-3-1, 4-5-1, 3-4-3, 5-3-2, 5-4-1, 5-2-3.")
    xi.add_argument("--matchday", type=int, default=None,
                    help="Matchday number, e.g. 6. Defaults to the next gameweek.")
    xi.add_argument("--upcoming", action="store_true",
                    help="Show the best XI for each of the next 3 gameweeks.")
    xi.set_defaults(func=cmd_xi)

    scout = sub.add_parser("scout", help="Scout view for a player or team across all competitions.")
    scout.add_argument("query", help="Player or team name, e.g. 'Mbappe' or 'Real Madrid'.")
    scout.set_defaults(func=cmd_scout)

    watch = sub.add_parser("watch", help="Players to watch this week.")
    watch.add_argument("--limit", type=int, default=10, help="How many players to show.")
    watch.set_defaults(func=cmd_watch)

    status = sub.add_parser("status", help="Show who is qualified, in the play-offs, in the elimination zone or out.")
    status.set_defaults(func=cmd_status)

    export = sub.add_parser("export", help="Write the latest table, projections and watch list to docs/data.json for the dashboard.")
    export.add_argument("--output", default=None, help="Output path (default: docs/data.json in the repo).")
    export.set_defaults(func=cmd_export)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
