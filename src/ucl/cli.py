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
from .store import Store

UCL = espn_mod.UCL
SEASON = espn_mod.SEASON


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


def _refresh_league(client, store, league, fetch_schedules=True,
                    seasons=(SEASON,)):
    """Fetch a league's teams, standings and (for UCL) every team's
    schedule into the cache. Returns (teams, standings rows, matches).

    Schedules are fetched for the current season plus the given past
    seasons, so head-to-head history covers more than the current
    campaign. Standings are always the current season only."""
    teams_raw = client.teams(league)
    league_teams = [
        parse_team(t["team"])
        for t in teams_raw["sports"][0]["leagues"][0]["teams"]
    ]
    store.upsert_teams(league_teams, league)

    standings_raw = client.standings(league)
    entries = []
    for group in standings_raw.get("children", []):
        for entry in group.get("standings", {}).get("entries", []):
            entries.append(parse_standings_entry(entry))
    store.upsert_standings(entries, league)

    matches = []
    seen = set()
    if fetch_schedules:
        for season in seasons:
            with ThreadPoolExecutor(max_workers=12) as pool:
                schedules = list(
                    pool.map(
                        lambda t: client.team_schedule(league, t["espn_id"], season=season),
                        league_teams,
                    )
                )
            for schedule in schedules:
                for raw_event in schedule.get("events", []):
                    match = parse_event(raw_event, league)
                    if match["espn_id"] not in seen:
                        seen.add(match["espn_id"])
                        matches.append(match)
        # Fixtures: the schedule endpoint only returns played matches,
        # so sweep the scoreboard over upcoming matchdays.
        with ThreadPoolExecutor(max_workers=12) as pool:
            boards = list(
                pool.map(
                    lambda d: client.scoreboard(league, date=d),
                    _upcoming_matchday_dates(),
                )
            )
        for board in boards:
            for raw_event in board.get("events", []):
                match = parse_event(raw_event, league)
                if match["espn_id"] not in seen:
                    seen.add(match["espn_id"])
                    matches.append(match)
        store.upsert_matches(matches)

    return league_teams, entries, matches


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


def _refresh_players(client, store):
    """Fetch every UCL athlete's profile and season stats, plus
    per-match goal/assist/card involvement from finished matches."""
    page = client.athletes_page(UCL, page=1, page_size=1000)
    total = page.get("count", 0)
    pages = page.get("pageCount", 1)
    athlete_ids = parse_athlete_ids(page)
    for page_no in range(2, pages + 1):
        athlete_ids.extend(
            parse_athlete_ids(client.athletes_page(UCL, page=page_no, page_size=1000))
        )
    print(f"Found {len(athlete_ids)} athletes (of {total} listed).")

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
    store.upsert_players(players)
    for espn_id, stats in stats_map.items():
        store.upsert_player_stats(espn_id, stats)
    print(f"Stored {len(players)} players with season stats.")

    finished_matches = [
        dict(r)
        for r in store.conn.execute(
            "SELECT * FROM matches WHERE league = ? AND state = 'post'",
            (UCL,),
        ).fetchall()
    ]
    print(f"Reading goal involvement from {len(finished_matches)} finished matches...")
    with ThreadPoolExecutor(max_workers=12) as pool:
        summaries = list(
            pool.map(
                lambda m: (m, client.match_summary(UCL, m["espn_id"])),
                finished_matches,
            )
        )
    events_recorded = 0
    for match, summary in summaries:
        for event in parse_key_events(summary):
            store.record_player_event(
                event["athlete_id"], match["espn_id"], match.get("date"),
                event["event_type"],
            )
            events_recorded += 1
    store.commit()
    print(f"Recorded {events_recorded} goal/assist/card events.")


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
    with ThreadPoolExecutor(max_workers=12) as pool:
        schedules = list(
            pool.map(
                lambda item: client.team_schedule(item[1], item[0]["espn_id"]),
                wanted,
            )
        )
    matches, seen = [], set()
    for (team, league), schedule in zip(wanted, schedules):
        for raw_event in schedule.get("events", []):
            match = parse_event(raw_event, league)
            if match["espn_id"] not in seen:
                seen.add(match["espn_id"])
                matches.append(match)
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
        teams, entries, matches = _refresh_league(
            client, store, UCL, seasons=(SEASON, SEASON - 1, SEASON - 2)
        )
        _refresh_domestic(client, store, teams)
        store.set_meta(
            "last_refresh", datetime.now(timezone.utc).isoformat()
        )
        print(f"Refreshed {len(teams)} UCL teams, {len(entries)} standings rows, "
              f"{len(matches)} matches.")
        if args.full:
            _refresh_players(client, store)
            store.set_meta(
                "last_full_refresh", datetime.now(timezone.utc).isoformat()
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
    if player.get("age"):
        lines[0] += f" · age {player['age']}"
    if player.get("jersey"):
        lines[0] += f" · #{player['jersey']}"

    from .elimination import team_status

    if player.get("team_id"):
        _status, detail = team_status(store, player["team_id"])
        if _status == "eliminated":
            lines.append(f"Note: {team_name} are out of the competition ({detail}).")
    lines.append("")
    lines.append(
        f"UCL this season: {int(stats.appearances)} apps "
        f"({int(stats.starts)} starts), {int(stats.minutes)} mins"
    )
    lines.append(
        f"Attacking: {int(stats.goals)} goals, {int(stats.assists)} assists, "
        f"{int(stats.shots)} shots ({int(stats.shots_on_target)} on target), "
        f"{int(stats.big_chances_created)} big chances created"
    )
    lines.append(
        f"Other: {int(stats.recoveries)} recoveries, "
        f"{int(stats.yellow_cards)} yellow, {int(stats.red_cards)} red"
    )
    per90 = stats.per_90
    if per90:
        lines.append(
            f"Per 90: {per90['goals']:.2f} goals, {per90['assists']:.2f} assists, "
            f"{per90['shots']:.2f} shots, {per90['shots_on_target']:.2f} on target"
        )
    total_points, breakdown = fantasy_points(stats_raw, player.get("position"))
    if total_points:
        parts = ", ".join(f"{v:+d} {k}" for k, v in breakdown.items())
        lines.append(f"Fantasy points (UCL, this season): {total_points} ({parts})")

    events = store.player_events(player["espn_id"])
    recent = events[-5:][::-1]
    lines.append("")
    lines.append("Recent UCL goal involvement:")
    if not recent:
        lines.append("  (no goals or assists recorded yet)")
    for event in recent:
        match = store.get_match(event["match_id"])
        if match:
            if str(match["home_id"]) == str(player["team_id"]):
                opponent = match["away_name"]
                venue = "home"
            else:
                opponent = match["home_name"]
                venue = "away"
            scoreline = (
                f"{match['home_score']}-{match['away_score']}"
                if match.get("home_score") is not None else "vs"
            )
            lines.append(
                f"  {_format_date(event.get('date'))}  "
                f"{event['event_type']} vs {opponent} ({venue}, {scoreline})"
            )
        else:
            lines.append(f"  {_format_date(event.get('date'))}  {event['event_type']}")
    return "\n".join(lines)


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
    wins_a = sum(1 for m in meetings if m["winner_id"] == str(team_a["espn_id"]))
    wins_b = sum(1 for m in meetings if m["winner_id"] == str(team_b["espn_id"]))
    draws = len(meetings) - wins_a - wins_b
    goals_a = sum(
        m["home_score"] if m["home_name"] == team_a["name"] else m["away_score"]
        for m in meetings
    )
    goals_b = sum(
        m["home_score"] if m["home_name"] == team_b["name"] else m["away_score"]
        for m in meetings
    )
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
        elif str(fixture["home_id"]) == str(player.get("team_id")):
            fixture_text = f"vs {fixture['away_name']} (H)"
        else:
            fixture_text = f"at {fixture['home_name']} (A)"
        lines.append(
            f"{i:>2}  {player['name']:<22} {player.get('position') or '?':>3}  "
            f"{entry['team_name']:<18} {fixture_text:<28} "
            f"{entry['expected_points']:>5.2f}"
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
        lines.append(
            f"{i:>2}. {player['name']} ({pick['team_name']}) — "
            f"{pick['expected_points']:.2f} pts projected — {pick['reason']}"
        )
    return "\n".join(lines)


def cmd_export(args):
    from .export import export_payload

    store = Store()
    try:
        repo_root = Path(__file__).resolve().parents[2]
        output = Path(args.output) if args.output else repo_root / "docs" / "data.json"
        path, payload = export_payload(store, output)
        print(f"Wrote {path} ({len(payload['table'])} teams, "
              f"{len(payload['watch'])} watch, "
              f"{len(payload['projections'])} projections)")
    finally:
        store.close()
    return 0


def cmd_status(args):
    from .elimination import league_phase_complete, team_status

    store = Store()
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
    try:
        print(format_project(store, limit=args.limit))
    finally:
        store.close()
    return 0


def cmd_watch(args):
    store = Store()
    try:
        print(format_watch(store, limit=args.limit))
    finally:
        store.close()
    return 0


def cmd_h2h(args):
    store = Store()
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
    try:
        print(format_player_report(store, args.query))
    except LookupError as exc:
        print(str(exc))
        return 1
    finally:
        store.close()
    return 0


def _format_date(iso_date):
    if not iso_date:
        return "?"
    try:
        return datetime.fromisoformat(iso_date.replace("Z", "+00:00")).strftime("%a %d %b %Y")
    except ValueError:
        return iso_date[:10]


def _match_line(match, focus_id=None):
    date = _format_date(match.get("date"))
    home = match["home_name"]
    away = match["away_name"]
    if match.get("home_score") is not None:
        scoreline = f"{match['home_score']}-{match['away_score']}"
    else:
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

    lines.append("")
    lines.append("Recent results:")
    for match in matches[-5:][::-1]:
        lines.append("  " + _match_line(match))
    if not matches:
        lines.append("  (none yet)")

    upcoming = [
        m for m in store.matches_for_team(team_id, league=UCL)
        if m.get("state") != "post"
    ]
    upcoming.sort(key=lambda m: m.get("date") or "")
    lines.append("")
    lines.append("Upcoming fixtures:")
    for match in upcoming[:5]:
        lines.append("  " + _match_line(match))
    if not upcoming:
        lines.append("  (none scheduled)")
    return "\n".join(lines)


def format_fixtures(store, team=None, limit=10):
    if team:
        resolved = resolve_team(store, team)
        matches = [
            m for m in store.matches_for_team(resolved["espn_id"], league=UCL)
            if m.get("state") != "post"
        ]
        matches.sort(key=lambda m: m.get("date") or "")
        title = f"Upcoming fixtures — {resolved['name']}"
    else:
        matches = store.upcoming_fixtures(league=UCL, limit=limit)
        title = "Upcoming UCL fixtures"
    lines = [title]
    for match in matches[:limit]:
        lines.append("  " + _match_line(match))
    if not matches:
        lines.append("  (none scheduled)")
    return "\n".join(lines)


def cmd_team(args):
    store = Store()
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
