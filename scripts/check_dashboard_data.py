#!/usr/bin/env python3
"""Publish guard for docs/data.json, run by the refresh workflow.

Fails (exit 1) when the export is broken or stale: wrong table
size, empty player pool, missing XI, a ruled-out player still in
the pool, or generated_at older than --max-age-hours. Those mean
publishing would replace good dashboard data with bad data.

Injury problems only warn. A dead injury source must not freeze
the whole dashboard again: fresh ESPN data with stale injury
data (which the dashboard now banners as stale) beats no update
at all. The old guard failed the publish when ruled_out was
empty, which is exactly what a cold cache produced, so the
dashboard stayed frozen at 29 Nov 2026 while every run failed.

    python scripts/check_dashboard_data.py [--max-age-hours 48]
"""

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Identity is the app's, not a second copy here: this guard
# keyed clubs, teams and player ids on their raw spelling, so
# "Arsenal"/"arsenal "/"Arsenal FC" published four from one
# club, a table listing "Team0" and "team0 " passed as 36
# distinct teams, and player_id "01" beside 1 was two players
# in the pool while a ruled-out "01" was not the pool's 1.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.models import canonical_id, club_key, name_key


def _parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _rows(value):
    """Dict rows from a payload list; anything else is no rows,
    and the caller reports the shortfall instead of crashing."""
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def check(data, now=None, max_age_hours=48, injuries_max_age_hours=72,
          _current=True):
    """Return (problems, warnings) for an exported payload."""
    now = now or datetime.now(timezone.utc)
    problems = []
    warnings = []
    if not isinstance(data, dict):
        return ["payload is not a JSON object"], warnings
    for label, hours in (("max-age-hours", max_age_hours),
                         ("injuries-max-age-hours",
                          injuries_max_age_hours)):
        # --max-age-hours inf waved a years-old export through
        # as fresh; NaN compared False against every age.
        if _number(hours) is None or hours <= 0:
            problems.append(f"{label} {hours!r} is not a positive number")
    max_age_hours = _number(max_age_hours) or 48
    injuries_max_age_hours = _number(injuries_max_age_hours) or 72

    table = _rows(data.get("table"))
    if len(table) != 36:
        problems.append(f"table has {len(table)} teams, expected 36")
    table_teams = [name_key(row.get("team")) for row in table
                   if name_key(row.get("team"))]
    if len(table_teams) != len(set(table_teams)):
        # 36 copies of one club passed the size check.
        problems.append("table lists the same team more than once")
    if table and len(table_teams) != len(table):
        problems.append("table has a team with no usable name")
    # Table arithmetic: 36 distinct clubs with rank 1 each,
    # played 8, no wins/draws/losses and 99 points passed every
    # check above. Where the export carries the numbers, they
    # must add up; ranks must be 1..36 once each.
    def _whole(value):
        number = _number(value)
        return (int(number) if number is not None
                and number.is_integer() and number >= 0 else None)

    ranks = [_whole(row.get("rank")) for row in table]
    if table and any(r is not None for r in ranks) and \
            sorted(r for r in ranks if r is not None) != \
            list(range(1, len(table) + 1)):
        problems.append("table ranks are not 1..36 once each")
    for row in table:
        played, wins = _whole(row.get("played")), _whole(row.get("wins"))
        draws, losses = _whole(row.get("draws")), _whole(row.get("losses"))
        points = _whole(row.get("points"))
        goals_for = _whole(row.get("goals_for"))
        goals_against = _whole(row.get("goals_against"))
        goal_diff = _number(row.get("goal_difference"))
        bad = (
            (None not in (played, wins, draws, losses)
             and played != wins + draws + losses)
            or (None not in (points, wins, draws)
                and points != 3 * wins + draws)
            or (None not in (goals_for, goals_against)
                and goal_diff is not None
                and goal_diff != goals_for - goals_against)
            or (played is not None and played > 8)
        )
        if bad:
            problems.append(
                f"table row for {row.get('team')!r} does not add up "
                f"(played {row.get('played')}, {row.get('wins')}W "
                f"{row.get('draws')}D {row.get('losses')}L, "
                f"{row.get('points')} pts, GD "
                f"{row.get('goal_difference')})")
            break
    players = _rows(data.get("players"))
    if not players:
        problems.append("player pool is empty")
    if not data.get("xi"):
        problems.append("best XI is missing")

    generated_at = _parse_time(data.get("generated_at"))
    if generated_at is None:
        problems.append("generated_at is missing or unparseable")
    elif generated_at - now > timedelta(hours=1):
        # A future timestamp is a broken clock or a hand-edited
        # file, not fresh data — the age check below would wave
        # it through as brand new forever.
        problems.append(
            f"generated_at {data.get('generated_at')} is in the "
            "future — the export timestamp cannot be trusted"
        )
    elif now - generated_at > timedelta(hours=max_age_hours):
        problems.append(
            f"generated_at {data.get('generated_at')} is more than "
            f"{max_age_hours}h old — the refresh did not land"
        )

    # Player IDs must be present and unique — name-keyed data
    # collides (two Pedrinhos in the live pool).
    ids = [canonical_id(p.get("player_id")) for p in players]
    if players and any(not i for i in ids):
        warnings.append("some pool players have no player_id")
    elif len(ids) != len(set(ids)):
        problems.append("duplicate player_id values in the pool")
    # XI sanity: 11 players, captain in XI, total = XI + captain.
    xi = data.get("xi") if isinstance(data.get("xi"), dict) else {}
    xi_players = _rows(xi.get("players"))
    if xi and len(xi_players) != 11:
        problems.append(f"best XI has {len(xi_players)} players, expected 11")
    if xi_players and name_key(xi.get("captain")) not in {
            name_key(p.get("player")) for p in xi_players}:
        problems.append("best XI captain is not in the XI")
    # The XI must be a legal Fantasy XI, not just eleven names:
    # the builder's no-cap fallback used to publish four players
    # from one club with nothing downstream noticing.
    if xi.get("club_cap_relaxed"):
        problems.append(
            "best XI was built without the 3-per-club cap "
            "(club_cap_relaxed) — it is not a legal Fantasy XI"
        )
    xi_ids = [canonical_id(p.get("player_id")) for p in xi_players
              if canonical_id(p.get("player_id")) is not None]
    if len(xi_ids) != len(set(xi_ids)):
        problems.append("best XI contains a player twice")
    club_counts = {}
    club_labels = {}
    for slot in xi_players:
        key = club_key(slot.get("team"))
        if key:
            club_counts[key] = club_counts.get(key, 0) + 1
            club_labels.setdefault(key, slot.get("team"))
        elif xi_players:
            # An unknown club was skipped, so eleven unknowns
            # passed the 3-per-club cap by being uncountable.
            problems.append("best XI has a player with no club")
            break
    for key, count in sorted(club_counts.items()):
        if count > 3:
            problems.append(
                f"best XI has {count} players from "
                f"{club_labels[key]} (max 3 per club)"
            )
    formation = str(xi.get("formation") or "").strip()
    parts = formation.split("-")
    if xi_players and not (len(parts) >= 3
                           and all(p.isdigit() for p in parts)):
        problems.append(f"best XI formation {formation!r} is unreadable")
    if xi_players and len(parts) >= 3 and all(p.isdigit() for p in parts):
        # 4-2-3-1 is 4-5-1 in squad counts: sum the middle lines.
        wanted = {"G": 1, "D": int(parts[0]),
                  "M": sum(int(p) for p in parts[1:-1]),
                  "F": int(parts[-1])}
        # Matching the shape is not being a legal shape:
        # 2-3-5 and 3-6-1 matched their own counts and
        # published, though no squad (5D/5M/3F, at least
        # 3 defenders and 2 midfielders) can field them.
        if not (3 <= wanted["D"] <= 5 and 2 <= wanted["M"] <= 5
                and 1 <= wanted["F"] <= 3
                and wanted["D"] + wanted["M"] + wanted["F"] == 10):
            problems.append(
                f"best XI formation {formation} is not a legal "
                "UCL Fantasy formation")
        got = {}
        for slot in xi_players:
            if slot.get("position"):
                got[slot["position"]] = got.get(slot["position"], 0) + 1
        if got != wanted:
            problems.append(
                f"best XI positions {got} do not match formation {formation}"
            )
    # The pitch marks the captain from the per-slot flag and
    # the total line names xi["captain"]: two flagged slots
    # showed two (C)s for one doubled score, and none showed
    # a captain the pitch never marked. Only judged when the
    # export carries flags at all.
    if xi_players and any("captain" in slot for slot in xi_players):
        flagged = [slot for slot in xi_players
                   if slot.get("captain") is True]
        if len(flagged) != 1 or (
                xi.get("captain") and flagged and
                name_key(flagged[0].get("player"))
                != name_key(xi.get("captain"))):
            problems.append(
                "best XI captain flag does not mark exactly "
                "the named captain")
    # The headline total must be the XI sum plus the captain's
    # extra copy — the comment above always claimed this check.
    # Its no-captain twin is displayed beside it and was never
    # checked: 999 published next to a correct headline total.
    if xi_players and (xi.get("total_points") is not None
                       or xi.get("total_points_no_captain") is not None):
        total = _number(xi.get("total_points"))
        no_captain = _number(xi.get("total_points_no_captain"))
        slot_points = [_number(p.get("expected_points"))
                       for p in xi_players]
        captain_slots = [
            _number(p.get("expected_points")) for p in xi_players
            if name_key(p.get("player"))
            and name_key(p.get("player")) == name_key(xi.get("captain"))]
        if (xi.get("total_points") is not None and total is None) \
                or (xi.get("total_points_no_captain") is not None
                    and no_captain is None) \
                or any(v is None for v in slot_points):
            problems.append(
                "best XI total or expected_points is not a number")
        else:
            if no_captain is not None and abs(
                    no_captain - sum(slot_points)) > 0.05:
                problems.append(
                    f"best XI total_points_no_captain "
                    f"{xi['total_points_no_captain']} does not match "
                    f"XI sum {round(sum(slot_points), 2)}")
            if total is not None and captain_slots \
                    and len(set(captain_slots)) > 1:
                # Captain is a name in the export; two same-name
                # slots make the doubled score ambiguous.
                problems.append(
                    "best XI captain name matches two different scores")
            elif total is not None and captain_slots and abs(
                    total - (sum(slot_points) + captain_slots[0])) > 0.05:
                problems.append(
                    f"best XI total {xi['total_points']} does not match "
                    f"XI sum {round(sum(slot_points), 2)} + captain "
                    f"{captain_slots[0]}"
                )
    # Every other XI the dashboard can show gets the same
    # legality checks, not just the headline one: a relaxed or
    # over-cap formation XI was publishable while the default
    # was clean. Re-run check() on a copy carrying that XI as
    # the headline and keep only the XI problems.
    by_formation = data.get("xi_by_formation")
    other_xis = [
        (formation, xi, True)
        for formation, xi in
        (by_formation.items() if isinstance(by_formation, dict) else [])
    ] + [
        (f"{upcoming.get('label', 'upcoming')} {formation}", xi, False)
        for upcoming in _rows(data.get("upcoming_xi"))
        for formation, xi in (
            upcoming.get("formations").items()
            if isinstance(upcoming.get("formations"), dict) else [])
    ]
    for label, other, is_current in other_xis:
        if not other:
            problems.append(f"{label} XI is missing")
            continue
        copy = dict(data, xi=other, xi_by_formation={},
                    upcoming_xi=[], matchday_dates={})
        sub_problems, _ = check(
            copy, now=now, max_age_hours=max_age_hours,
            injuries_max_age_hours=injuries_max_age_hours,
            _current=is_current)
        for problem in sub_problems:
            if "XI" in problem:
                problems.append(f"{label}: {problem}")
    # A matchday whose dates have all passed is history, however
    # fresh the export timestamp is (stale fixtures still marked
    # upcoming in the cache).
    md = data.get("matchday_dates")
    md_dates = md.get("dates") if isinstance(md, dict) else None
    md_dates = md_dates if isinstance(md_dates, list) else []
    valid_dates = []
    for value in md_dates:
        try:
            valid_dates.append(
                datetime.fromisoformat(str(value)[:10]).date().isoformat()
                if isinstance(value, str) else None)
        except ValueError:
            valid_dates.append(None)
    if md_dates and any(d is None for d in valid_dates):
        problems.append(f"matchday dates {md_dates} are unreadable")
    elif valid_dates and max(valid_dates) < now.date().isoformat():
        problems.append(
            f"matchday dates {md_dates} have all passed — the XI "
            "and projections are for a past matchday"
        )
    # NaN/Infinity are not JSON: Python's loader accepts them,
    # the dashboard's parser does not, and every comparison
    # below with NaN is False, so they sailed through.
    def _bad_number(value):
        return isinstance(value, float) and not math.isfinite(value)

    if any(_bad_number(p.get("expected_points")) for p in players):
        problems.append("player pool has non-finite expected_points")
    for label in ("projections", "watch"):
        rows = _rows(data.get(label))
        if any(_bad_number(r.get("expected_points")) for r in rows):
            problems.append(f"{label} has non-finite expected_points")
    # A pool of negative projections passed: the implausible-top
    # check only looked upwards, and a negative expected score
    # for every player is a model break, not a pick list. (One
    # player's projection can dip below zero on card/conceded
    # terms; the pool top cannot.)
    pool_points = [_number(p.get("expected_points")) for p in players]
    if pool_points and all(v is not None and v < 0 for v in pool_points):
        problems.append("every pool projection is negative")
    if _bad_number(xi.get("total_points")) or any(
            _bad_number(p.get("expected_points"))
            for p in xi_players):
        problems.append("best XI has non-finite expected_points")
    # Absurd projections signal a model/data break, not a pick.
    if any(_number(p.get("expected_points")) is None
           and not _bad_number(p.get("expected_points"))
           for p in players):
        problems.append("player pool has non-numeric expected_points")
    top = max(
        (_number(p.get("expected_points")) or 0 for p in players),
        default=0)
    if top > 14:
        problems.append(f"top projection {top} pts is implausibly high")
    elif top > 11:
        warnings.append(f"top projection {top} pts looks inflated")
    # Watch must not repeat projections verbatim.
    watch = [w.get("player") for w in _rows(data.get("watch"))]
    proj = [w.get("player")
            for w in _rows(data.get("projections"))[:len(watch)]]
    if watch and watch == proj:
        warnings.append("watch list duplicates the projections list")
    # Match ruled-out players by ID where the export carries one:
    # names collide (two Pedrinhos), so a name match can fail a
    # good export or pass a bad one.
    pool_ids = {canonical_id(p.get("player_id")) for p in players
                if canonical_id(p.get("player_id")) is not None}
    in_pool = {name_key(p.get("player")) for p in players
               if name_key(p.get("player"))}
    # The pool was the only surface checked: a ruled-out
    # player could still start in the headline XI or sit in
    # the swap alternates, one tap from the pitch. A later
    # matchday's XI is exempt (_current False): today's
    # ruling-out is flagged there, not applied.
    alternates = data.get("alternates")
    alternate_rows = [
        row for rows in
        (alternates.values() if isinstance(alternates, dict) else [])
        for row in _rows(rows)]

    def _ruled_matches(ruled, rows):
        ruled_id = canonical_id(ruled.get("player_id"))
        if ruled_id is not None:
            return any(canonical_id(row.get("player_id")) == ruled_id
                       for row in rows)
        return any(name_key(row.get("player"))
                   and name_key(row.get("player"))
                   == name_key(ruled.get("player")) for row in rows)

    for ruled in _rows(data.get("ruled_out")):
        ruled_id = canonical_id(ruled.get("player_id"))
        still_in = (
            ruled_id in pool_ids if ruled_id is not None
            else name_key(ruled.get("player")) in in_pool
        )
        if still_in:
            problems.append(
                f"{ruled.get('player')} is ruled out but still "
                "in the pool"
            )
        if _current and _ruled_matches(ruled, xi_players):
            problems.append(
                f"{ruled.get('player')} is ruled out but still "
                "in the best XI")
        if _current and _ruled_matches(ruled, alternate_rows):
            problems.append(
                f"{ruled.get('player')} is ruled out but still "
                "offered as a swap alternate")

    injuries_at = _parse_time(data.get("injuries_updated"))
    if injuries_at is None:
        warnings.append(
            "injuries_updated is missing — injury data did not land"
        )
    elif injuries_at - now > timedelta(hours=1):
        warnings.append(
            f"injury data timestamp {data.get('injuries_updated')} "
            "is in the future and cannot be trusted"
        )
    elif now - injuries_at > timedelta(hours=injuries_max_age_hours):
        warnings.append(
            f"injury data is from {data.get('injuries_updated')}, "
            f"more than {injuries_max_age_hours}h old"
        )
    health = data.get("injury_health")
    alerts = health.get("alerts") if isinstance(health, dict) else None
    for alert in alerts if isinstance(alerts, list) else []:
        warnings.append(str(alert))
    if not _rows(data.get("ruled_out")):
        warnings.append(
            "ruled_out is empty — no injury source matched any "
            "players (cold cache, or every injury feed is down)"
        )
    return problems, warnings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "path", nargs="?", default="docs/data.json",
        help="export to check (default: docs/data.json)",
    )
    parser.add_argument("--max-age-hours", type=float, default=48)
    parser.add_argument(
        "--injuries-max-age-hours", type=float, default=72
    )
    args = parser.parse_args(argv)

    try:
        data = json.loads(Path(args.path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"dashboard guard FAILED: cannot read {args.path}: {exc}")
        return 1
    problems, warnings = check(
        data,
        max_age_hours=args.max_age_hours,
        injuries_max_age_hours=args.injuries_max_age_hours,
    )
    for warning in warnings:
        print(f"dashboard guard warning: {warning}")
    if problems:
        for problem in problems:
            print(f"dashboard guard FAILED: {problem}")
        return 1
    print(
        "dashboard guard ok: "
        f"{len(_rows(data.get('table')))} teams, "
        f"{len(_rows(data.get('players')))} players, "
        f"{len(_rows(data.get('ruled_out')))} ruled out, "
        f"data as of {data.get('generated_at')}, "
        f"injuries as of {data.get('injuries_updated')}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
