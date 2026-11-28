"""Command-line interface for Champions League Analytics.

Usage (from the repository root):
    python run.py refresh [--full]
    python run.py table
"""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import espn as espn_mod
from .espn import EspnClient, parse_event, parse_standings_entry, parse_team
from .form import form_string
from .store import Store

UCL = espn_mod.UCL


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
    if fetch_schedules:
        with ThreadPoolExecutor(max_workers=12) as pool:
            schedules = list(
                pool.map(
                    lambda t: client.team_schedule(league, t["espn_id"]),
                    league_teams,
                )
            )
        seen = set()
        for schedule in schedules:
            for raw_event in schedule.get("events", []):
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

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
