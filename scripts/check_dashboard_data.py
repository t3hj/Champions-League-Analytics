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


def _parse_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def check(data, now=None, max_age_hours=48, injuries_max_age_hours=72):
    """Return (problems, warnings) for an exported payload."""
    now = now or datetime.now(timezone.utc)
    problems = []
    warnings = []

    table = data.get("table") or []
    if len(table) != 36:
        problems.append(f"table has {len(table)} teams, expected 36")
    players = data.get("players") or []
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
    ids = [p.get("player_id") for p in players]
    if players and any(not i for i in ids):
        warnings.append("some pool players have no player_id")
    elif len(ids) != len(set(ids)):
        problems.append("duplicate player_id values in the pool")
    # XI sanity: 11 players, captain in XI, total = XI + captain.
    xi = data.get("xi") or {}
    xi_players = xi.get("players") or []
    if xi and len(xi_players) != 11:
        problems.append(f"best XI has {len(xi_players)} players, expected 11")
    if xi_players and xi.get("captain") not in {p.get("player") for p in xi_players}:
        problems.append("best XI captain is not in the XI")
    # The XI must be a legal Fantasy XI, not just eleven names:
    # the builder's no-cap fallback used to publish four players
    # from one club with nothing downstream noticing.
    if xi.get("club_cap_relaxed"):
        problems.append(
            "best XI was built without the 3-per-club cap "
            "(club_cap_relaxed) — it is not a legal Fantasy XI"
        )
    xi_ids = [str(p.get("player_id")) for p in xi_players
              if p.get("player_id")]
    if len(xi_ids) != len(set(xi_ids)):
        problems.append("best XI contains a player twice")
    club_counts = {}
    for slot in xi_players:
        if slot.get("team"):
            club_counts[slot["team"]] = club_counts.get(slot["team"], 0) + 1
    for team, count in sorted(club_counts.items()):
        if count > 3:
            problems.append(
                f"best XI has {count} players from {team} (max 3 per club)"
            )
    formation = str(xi.get("formation") or "")
    parts = formation.split("-")
    if xi_players and len(parts) >= 3 and all(p.isdigit() for p in parts):
        # 4-2-3-1 is 4-5-1 in squad counts: sum the middle lines.
        wanted = {"G": 1, "D": int(parts[0]),
                  "M": sum(int(p) for p in parts[1:-1]),
                  "F": int(parts[-1])}
        got = {}
        for slot in xi_players:
            if slot.get("position"):
                got[slot["position"]] = got.get(slot["position"], 0) + 1
        if got and got != wanted:
            problems.append(
                f"best XI positions {got} do not match formation {formation}"
            )
    # The headline total must be the XI sum plus the captain's
    # extra copy — the comment above always claimed this check.
    if xi_players and xi.get("total_points") is not None:
        xi_sum = sum(p.get("expected_points") or 0 for p in xi_players)
        captain_pts = next(
            (p.get("expected_points") or 0 for p in xi_players
             if p.get("player") == xi.get("captain")), 0)
        if abs(xi["total_points"] - (xi_sum + captain_pts)) > 0.05:
            problems.append(
                f"best XI total {xi['total_points']} does not match "
                f"XI sum {round(xi_sum, 2)} + captain {captain_pts}"
            )
    # Every other XI the dashboard can show gets the same
    # legality checks, not just the headline one: a relaxed or
    # over-cap formation XI was publishable while the default
    # was clean. Re-run check() on a copy carrying that XI as
    # the headline and keep only the XI problems.
    other_xis = [
        (formation, xi)
        for formation, xi in (data.get("xi_by_formation") or {}).items()
    ] + [
        (f"{upcoming.get('label', 'upcoming')} {formation}", xi)
        for upcoming in data.get("upcoming_xi") or []
        for formation, xi in (upcoming.get("formations") or {}).items()
    ]
    for label, other in other_xis:
        if not other:
            problems.append(f"{label} XI is missing")
            continue
        copy = dict(data, xi=other, xi_by_formation={},
                    upcoming_xi=[], matchday_dates={})
        sub_problems, _ = check(
            copy, now=now, max_age_hours=max_age_hours,
            injuries_max_age_hours=injuries_max_age_hours)
        for problem in sub_problems:
            if "XI" in problem:
                problems.append(f"{label}: {problem}")
    # A matchday whose dates have all passed is history, however
    # fresh the export timestamp is (stale fixtures still marked
    # upcoming in the cache).
    md_dates = (data.get("matchday_dates") or {}).get("dates") or []
    if md_dates and max(md_dates) < now.date().isoformat():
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
    if _bad_number(xi.get("total_points")) or any(
            _bad_number(p.get("expected_points"))
            for p in xi_players):
        problems.append("best XI has non-finite expected_points")
    # Absurd projections signal a model/data break, not a pick.
    top = max(
        (p.get("expected_points") or 0 for p in players
         if not _bad_number(p.get("expected_points"))),
        default=0)
    if top > 14:
        problems.append(f"top projection {top} pts is implausibly high")
    elif top > 11:
        warnings.append(f"top projection {top} pts looks inflated")
    # Watch must not repeat projections verbatim.
    watch = [w.get("player") for w in data.get("watch") or []]
    proj = [w.get("player") for w in (data.get("projections") or [])[:len(watch)]]
    if watch and watch == proj:
        warnings.append("watch list duplicates the projections list")
    # Match ruled-out players by ID where the export carries one:
    # names collide (two Pedrinhos), so a name match can fail a
    # good export or pass a bad one.
    pool_ids = {str(p.get("player_id")) for p in players if p.get("player_id")}
    in_pool = {p.get("player") for p in players}
    for ruled in data.get("ruled_out") or []:
        ruled_id = ruled.get("player_id")
        still_in = (
            str(ruled_id) in pool_ids if ruled_id
            else ruled.get("player") in in_pool
        )
        if still_in:
            problems.append(
                f"{ruled.get('player')} is ruled out but still "
                "in the pool"
            )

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
    for alert in (data.get("injury_health") or {}).get("alerts") or []:
        warnings.append(alert)
    if not (data.get("ruled_out") or []):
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
        f"{len(data.get('table') or [])} teams, "
        f"{len(data.get('players') or [])} players, "
        f"{len(data.get('ruled_out') or [])} ruled out, "
        f"data as of {data.get('generated_at')}, "
        f"injuries as of {data.get('injuries_updated')}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
