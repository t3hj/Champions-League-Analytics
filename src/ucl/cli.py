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

from . import espn as espn_mod
from .espn import EspnClient, parse_event, parse_standings_entry, parse_team
from .form import form_string
from .store import Store

UCL = espn_mod.UCL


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


def _refresh_league(client, store, league, fetch_schedules=True):
    """Fetch a league's teams, standings and (for UCL) every team's
    schedule into the cache. Returns (teams, standings rows, matches)."""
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
        with ThreadPoolExecutor(max_workers=12) as pool:
            schedules = list(
                pool.map(
                    lambda t: client.team_schedule(league, t["espn_id"]),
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


def cmd_refresh(args):
    client = EspnClient()
    store = Store()
    try:
        teams, entries, matches = _refresh_league(client, store, UCL)
        store.set_meta(
            "last_refresh", datetime.now(timezone.utc).isoformat()
        )
        print(f"Refreshed {len(teams)} UCL teams, {len(entries)} standings rows, "
              f"{len(matches)} matches.")
        print(f"Cache: {store.db_path}")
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
    store = Store()
    try:
        rows = store.standings(UCL)
        if not rows:
            print("No cached data. Run 'python run.py refresh' first.")
            return 1
        print(f"{'#':>2}  {'Team':<22} {'P':>2} {'W':>2} {'D':>2} {'L':>2} "
              f"{'GF':>3} {'GA':>3} {'GD':>3} {'Pts':>3}  Form")
        for row in rows:
            matches = store.matches_for_team(
                row["espn_id"], league=UCL, finished_only=True
            )
            form = form_string(matches, row["espn_id"])
            gd = row["goal_difference"]
            gd_text = f"+{gd}" if gd is not None and gd > 0 else str(gd)
            print(
                f"{row['rank']:>2}  {row['name']:<22} {row['played']:>2} "
                f"{row['wins']:>2} {row['draws']:>2} {row['losses']:>2} "
                f"{row['goals_for']:>3} {row['goals_against']:>3} "
                f"{gd_text:>3} {row['points']:>3}  {form}"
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

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
