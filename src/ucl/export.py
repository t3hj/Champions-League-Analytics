"""Export the latest table, projections and watch list to JSON for
the static GitHub Pages dashboard (docs/data.json)."""

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .form import form_string
from .elimination import team_status, zone_label
from .injury_health import injury_health
from .models import canonical_id, name_key, utc_date
from .payload_checks import (
    alternates_problems, other_xi_problems, ruled_matches,
    xi_problems)
from .points import CLEAN_SHEET_POINTS

UCL = "uefa.champions"


class ExportError(RuntimeError):
    """The new export looks broken and must not replace the
    published dashboard data."""


def build_payload(store):
    from .picks import watch_list
    from .project import rank_players, uefa_position
    from .scout import discipline, fixture_difficulty, injury_flag
    from .xi import (
        FORMATIONS, _fixture_by_team, alternates, best_xi,
        gameweek_clusters)

    clusters = gameweek_clusters(store, count=4)
    current = clusters[0] if clusters else None

    # Dates of this matchday's Tue/Wed pair, for the per-day
    # captain picks on the dashboard. UCL matchdays are Tue/Wed
    # pairs; the earliest fixture date is Tuesday.
    if current is not None:
        dates = sorted(
            {
                date
                for f in current["fixtures"]
                if (date := utc_date(f.get("date")))
            }
        )

        def _weekday(date):
            return datetime.fromisoformat(date).weekday()

        # By actual weekday, not position: MD8 is a single
        # Wednesday, and calling it "tue" labelled every
        # captain pick on the dashboard with the wrong night.
        matchday_dates = {
            "tue": next(
                (d for d in dates if _weekday(d) == 1), None),
            "wed": next(
                (d for d in dates if _weekday(d) in (2, 3)), None),
            "dates": dates,
        }
    else:
        matchday_dates = {"tue": None, "wed": None, "dates": []}

    # Next three fixtures per team, rated by opponent strength
    # and home/away (score 0.5–3.5, lower is easier), for the
    # fixture-difficulty strip and sort on the dashboard.
    abbr = {
        str(row["espn_id"]): (row["abbreviation"] or "")
        for row in store.conn.execute(
            "SELECT espn_id, abbreviation FROM teams"
        )
    }
    fixtures_map = {}
    for row in store.standings(UCL):
        fixtures = fixture_difficulty(store, row["espn_id"], count=3)
        for fx in fixtures:
            fx["opponent_abbr"] = abbr.get(
                str(fx.get("opponent_id")), ""
            ) or (fx.get("opponent") or "")[:3].upper()
        # First row wins: a duplicated standings row overwrote
        # the club's fixture strip with its own copy.
        fixtures_map.setdefault(row.get("name") or "?", fixtures)

    # Players ruled out by injury, joined to the player pool so
    # the dashboard can say why a name is missing instead of
    # silently dropping it. Ordered by goals + assists this
    # season, so the names a manager would actually miss (Kane,
    # Olise) come first.
    ruled = []
    # OUT and SUSPENDED alike: rank_players excludes both, but
    # this list only carried OUT, so a suspended player vanished
    # from the pool with no stub, no search hit and no reason.
    candidate_ids = {
        str(row[0])
        for row in store.conn.execute(
            "SELECT DISTINCT espn_id FROM injuries "
            "WHERE UPPER(status) IN ('OUT', 'SUSPENDED')"
        )
    }
    # Discipline suspensions (red card / yellow threshold) have
    # no injury row at all — collect those players too.
    for (espn_id,) in store.conn.execute(
        "SELECT espn_id FROM player_season_stats "
        "WHERE league = 'uefa.champions'"
    ):
        if discipline(store, str(espn_id)).get("suspended"):
            candidate_ids.add(str(espn_id))
    for espn_id in candidate_ids:
        flag = injury_flag(store, str(espn_id))
        disc = discipline(store, str(espn_id))
        if disc.get("suspended"):
            status, detail, source = (
                "SUSPENDED", disc.get("risk") or "suspended",
                "discipline")
        elif flag is not None and flag["status"] in ("OUT", "SUSPENDED"):
            status, detail, source = (
                flag["status"], flag["detail"], flag["source"])
        else:
            continue
        player = store.conn.execute(
            "SELECT * FROM players WHERE espn_id = ?", (str(espn_id),)
        ).fetchone()
        if player is None:
            continue
        team = store.get_team(player["team_id"])
        stats = store.player_stats(str(espn_id)) or {}
        def _count(value):
            import math

            if isinstance(value, bool):
                return 0
            try:
                number = float(value or 0)
            except (TypeError, ValueError, OverflowError):
                return 0
            # Infinite goals crashed int() and took the whole
            # export with it over a sort key.
            return int(number) if math.isfinite(number) \
                and number > 0 else 0

        relevance = _count(stats.get("goals")) + _count(
            stats.get("assists"))
        ruled.append(
            (
                relevance,
                {
                    "player": player["name"],
                    "player_id": str(player["espn_id"]),
                    "position": uefa_position(player),
                    "team": team["name"] if team else "?",
                    "status": status,
                    "detail": detail,
                    "source": source,
                },
            )
        )
    ruled.sort(key=lambda t: (-t[0], t[1]["player"]))
    # No silent cap: the list used to stop at 15 by goals+assists,
    # so a ruled-out goalkeeper could be missing from search and
    # from the squad-builder stubs entirely. The dashboard shows
    # the first 15 and says how many more there are.
    ruled_out = [entry for _, entry in ruled]

    def _enrich(entry):
        """Extra fields for a pool/projection entry: the fixture
        date (for the Tue/Wed split), the next-fixture difficulty
        score, the expected-points breakdown, discipline flags and,
        for goalkeepers and defenders, the clean-sheet
        probability."""
        # A fixture/breakdown spelled as text crashed the
        # export on .get; neither is usable data.
        fixture = entry.get("fixture")
        if not isinstance(fixture, dict):
            fixture = {}
        breakdown = entry.get("breakdown")
        if not isinstance(breakdown, dict):
            breakdown = {}
        pos = (entry["player"].get("position") or "").upper()
        next_fx = (fixtures_map.get(entry["team_name"]) or [None])[0]
        cs_prob = None
        if pos in ("G", "D", "M"):
            # Midfielders score 1 for a clean sheet too; hiding
            # the probability from them only hid a scored term.
            # The team's clean-sheet probability itself, not the
            # points term divided back out (that term is weighted
            # by the chance of reaching 60 minutes and carries
            # any DOUBT discount, so it understated the chance).
            if breakdown.get("clean_sheet_probability") is not None:
                cs_prob = breakdown["clean_sheet_probability"]
            elif "clean sheet" in breakdown:
                value = CLEAN_SHEET_POINTS.get(pos, 0)
                if value:
                    cs_prob = round(breakdown["clean sheet"] / value, 2)
        disc = discipline(store, entry["player"]["espn_id"])
        return {
            "fixture_date": utc_date(fixture.get("date")),
            "fixture_rating": next_fx["score"] if next_fx else None,
            "breakdown": {
                k: breakdown[k]
                for k in (
                    "appearance", "goals", "assists", "clean sheet",
                    "saves", "recoveries", "yellow cards",
                    "red cards", "goals conceded",
                )
                if k in breakdown
            },
            "discipline": {
                "yellows": disc.get("yellow_cards", 0),
                "reds": disc.get("red_cards", 0),
                "risk": disc.get("risk"),
                "suspended": bool(disc.get("suspended")),
                "ban_risk": bool(disc.get("ban_risk")),
            },
            "clean_sheet_prob": cs_prob,
            "participation": entry.get("participation"),
        }

    payload = {
        "generated_at": store.get_meta("last_refresh"),
        # When this file was written, as opposed to when the data
        # was fetched (generated_at). The dashboard ages the data
        # from generated_at and warns when it is stale.
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "matchday": current["matchday"] if current else None,
        "matchday_label": current["label"] if current else None,
        "table": [],
        "watch": [],
        "projections": [],
        # Player pool for the "My UCL Fantasy team" squad builder:
        # the top 500 players by expected points for this matchday's
        # fixtures, with position, team, fixture and injury flag.
        # OUT players are excluded by rank_players; DOUBT players
        # are kept and flagged. No prices — UEFA publishes none and
        # this project never invents them.
        "players": [],
        "formations": sorted(FORMATIONS),
        "xi": None,
        "xi_by_formation": {},
        "upcoming_xi": [],
        "alternates": {},
        # When the injury data was last refreshed (store meta
        # last_injuries_refresh). The dashboard shows it so a stale
        # or missing injury feed is visible, and the workflow guard
        # asserts it is recent before publishing.
        "injuries_updated": store.get_meta("last_injuries_refresh"),
        # Per-source injury coverage ages. injuries_updated alone
        # can look fresh (FPL landed) while the non-Premier-League
        # source has been dead for weeks — the
        # dashboard warns from this instead of hiding it.
        "injury_coverage": store.injury_coverage(),
        # Per-source health + alerts (stale/blocked sources), so
        # the dashboard and guard surface them without a human.
"injury_health": injury_health(store),
        # Players ruled out by injury (name, team, detail, source).
        "ruled_out": ruled_out,
        # Next three fixtures per team, for the dashboard's
        # fixture-difficulty strip and sort.
        "fixtures": fixtures_map,
        # Dates of this matchday's Tue/Wed pair, for the per-day
        # captain picks.
        "matchday_dates": matchday_dates,
        # Fantasy prices are not published by UEFA through any API,
        # so the dashboard shows no price or value column.
        "prices_available": False,
    }
    if current is not None:
        # Earliest fixture per club, as in xi.py: overwriting
        # priced a club on a stale second row in the same
        # matchday, and the ranked list handed to best_xi
        # carried that price into the XI.
        fixture_by_team = _fixture_by_team(current)
        for entry in rank_players(
            store, limit=500, fixture_by_team=fixture_by_team
        ):
            player = entry["player"]
            fixture = entry["fixture"]
            if fixture is None:
                fixture_text = "-"
            elif canonical_id(player.get("team_id")) is not None and canonical_id(fixture["home_id"]) == canonical_id(player.get("team_id")):
                fixture_text = f"vs {fixture['away_name']} (H)"
            else:
                fixture_text = f"at {fixture['home_name']} (A)"
            payload["players"].append(
                {
                    "player": player["name"],
                    "player_id": str(player["espn_id"]),
                    "position": player.get("position") or "?",
                    "team": entry["team_name"],
                    "expected_points": round(entry["expected_points"], 2),
                    "fixture": fixture_text,
                    "injury_status": entry.get("injury_status"),
                    "injury_detail": entry.get("injury_detail"),
                    **_enrich(entry),
                }
            )
    for row in store.standings(UCL):
        matches = store.matches_for_team(
            row["espn_id"], league=UCL, finished_only=True
        )
        status, _detail = team_status(store, row["espn_id"])
        payload["table"].append(
            {
                "rank": row["rank"],
                "team": row["name"],
                "played": row["played"],
                "wins": row["wins"],
                "draws": row["draws"],
                "losses": row["losses"],
                "goals_for": row["goals_for"],
                "goals_against": row["goals_against"],
                "goal_difference": row["goal_difference"],
                "points": row["points"],
                "form": form_string(matches, row["espn_id"]),
                "status": zone_label(store, row["espn_id"]),
                "eliminated": status == "eliminated",
            }
        )
    for pick in watch_list(store, limit=10):
        player = pick["player"]
        payload["watch"].append(
            {
                "player": player["name"],
                "player_id": str(player["espn_id"]),
                "position": player.get("position") or "?",
                "team": pick["team_name"],
                "expected_points": round(pick["expected_points"], 2),
                "reason": pick["reason"],
                "injury_status": pick.get("injury_status"),
            }
        )
    for entry in rank_players(store, limit=20):
        player = entry["player"]
        fixture = entry["fixture"]
        if fixture is None:
            fixture_text = "-"
        elif canonical_id(player.get("team_id")) is not None and canonical_id(fixture["home_id"]) == canonical_id(player.get("team_id")):
            fixture_text = f"vs {fixture['away_name']} (H)"
        else:
            fixture_text = f"at {fixture['home_name']} (A)"
        payload["projections"].append(
            {
                "player": player["name"],
                "player_id": str(player["espn_id"]),
                "position": player.get("position") or "?",
                "team": entry["team_name"],
                "fixture": fixture_text,
                "expected_points": round(entry["expected_points"], 2),
                "injury_status": entry.get("injury_status"),
                **_enrich(entry),
            }
        )

    def _xi_json(xi):
        if xi is None or xi.get("short"):
            return None
        return {
            "formation": xi["formation"],
            "matchday": xi.get("matchday"),
            "max_per_club": xi.get("max_per_club"),
            "label": xi["label"],
            "captain": xi["captain"],
            "captains": xi.get("captains"),
            "total_points": xi["total_points"],
            "total_points_no_captain": xi["total_points_no_captain"],
            "club_cap_relaxed": bool(xi.get("club_cap_relaxed")),
            "players": [
                {
                    "player": slot["player"]["name"],
                    "player_id": str(slot["player"]["espn_id"]),
                    "position": slot["position"],
                    "team": slot["team_name"],
                    "x": slot["x"],
                    "y": slot["y"],
                    "expected_points": slot["expected_points"],
                    "reason": slot["reason"],
                    "discipline": slot.get("discipline"),
                    "injury_status": slot.get("injury_status"),
                    "injury_detail": slot.get("injury_detail"),
                    "captain": slot["captain"],
                }
                for slot in xi["players"]
            ],
        }

    for i, cluster in enumerate(clusters):
        # One ranking per gameweek, reused for every formation
        # and the alternates instead of re-ranking the whole
        # pool 28 times per export.
        fixture_by_team = _fixture_by_team(cluster)
        ranked = rank_players(
            store, limit=10000, fixture_by_team=fixture_by_team,
            # Later matchdays: today's OUT/ban/DOUBT is flagged
            # as current, not treated as permanent.
            current_availability=(i == 0), matchdays_ahead=i)
        by_formation = {}
        for formation in sorted(FORMATIONS):
            xi_json = _xi_json(best_xi(
                store, formation=formation, gameweek=i, ranked=ranked))
            if xi_json is not None:
                by_formation[formation] = xi_json
        if not by_formation:
            continue
        if i == 0:
            # Default XI is the highest-total formation, not a
            # hardcoded 4-3-3 that may not be the best.
            payload["xi"] = max(
                by_formation.values(), key=lambda x: x["total_points"]
            )
            payload["xi_by_formation"] = by_formation
            payload["alternates"] = alternates(store, gameweek=0, ranked=ranked)
        else:
            payload["upcoming_xi"].append(
                {
                    "label": clusters[i]["label"],
                    "formations": by_formation,
                    "alternates": alternates(store, gameweek=i, ranked=ranked),
                }
            )
    return payload


def _payload_problems(payload, existing):
    """Why this payload must not replace the published data.

    Partial data is fine — a missing injury feed or a short
    watch list still publishes. What must never publish is an
    export that lost the substance the dashboard already had:
    no table, no player pool, no XI, or data older than what is
    already live. That is how a broken refresh would otherwise
    overwrite good data with an empty dashboard.
    """
    problems = []

    def _rows(value):
        # A string "table" counted its characters as teams and
        # a list predecessor crashed .get: shape first, then
        # counts, as everywhere else in this export.
        if not isinstance(value, list):
            return []
        return [row for row in value if isinstance(row, dict)]

    if not isinstance(payload, dict):
        return ["payload is not an object"]
    if existing is not None and not isinstance(existing, dict):
        # A corrupt predecessor cannot vouch for shrink checks;
        # freshness below still gates the publish.
        existing = None
    table = _rows(payload.get("table"))
    players = _rows(payload.get("players"))
    # Identity, not raw spelling: "Arsenal"/"arsenal " and
    # player_id "01"/1 (or 0/"0", dropped by a truthiness
    # filter) published as two teams/players.
    team_names = [name_key(row.get("team")) for row in table
                  if name_key(row.get("team"))]
    if len(team_names) != len(set(team_names)):
        problems.append("table lists the same team more than once")
    player_ids = [canonical_id(row.get("player_id"))
                  for row in players
                  if canonical_id(row.get("player_id")) is not None]
    if len(player_ids) != len(set(player_ids)):
        problems.append("player pool lists the same player twice")
    # XI legality is the publish guard's shared check, not a
    # weaker copy here: a blank captain, an illegal 2-3-5
    # formation, four from one club, a formation XI filed
    # under the wrong key and a striker offered as a
    # goalkeeper alternate all passed this gate and only
    # failed the guard after the file had been replaced.
    xi = payload.get("xi")
    if xi:
        xi_players = _rows(xi.get("players")) \
            if isinstance(xi, dict) else []
        xi_ids = [canonical_id(row.get("player_id"))
                  for row in xi_players
                  if canonical_id(row.get("player_id")) is not None]
        if len(xi_ids) != len(set(xi_ids)):
            problems.append("best XI does not list 11 distinct players")
        problems.extend(xi_problems(xi))
    other_problems, current_xi_players = other_xi_problems(payload)
    problems.extend(other_problems)
    problems.extend(alternates_problems(payload.get("alternates")))
    for upcoming in _rows(payload.get("upcoming_xi")):
        problems.extend(alternates_problems(
            upcoming.get("alternates"),
            label=f"{upcoming.get('label', 'upcoming')} alternates"))
    # A ruled-out player must not survive on any current
    # surface the dashboard presents as a pick. A later
    # matchday's XI/alternates are exempt: today's
    # ruling-out is flagged there, not applied.
    alternate_rows = [
        row for value in
        (payload.get("alternates").values()
         if isinstance(payload.get("alternates"), dict) else [])
        for row in _rows(value)]
    for ruled in _rows(payload.get("ruled_out")):
        surfaces = [
            ("player pool", players),
            ("best XI", _rows(xi.get("players"))
             if isinstance(xi, dict) else []),
            ("formation XI", current_xi_players),
            ("swap alternates", alternate_rows),
            ("projections list", _rows(payload.get("projections"))),
            ("watch list", _rows(payload.get("watch"))),
        ]
        for label, candidates in surfaces:
            if ruled_matches(ruled, candidates):
                problems.append(
                    f"{ruled.get('player')} is ruled out but "
                    f"still in the {label}")
                break
    if not table:
        problems.append("table is empty")
    # Freshness is checked whether or not a previous export
    # exists: a first publish from a month-old cache, or one
    # whose predecessor was corrupt, is still stale data.
    new_at = payload.get("generated_at")
    parsed_new = None
    if new_at:
        try:
            parsed_new = datetime.fromisoformat(
                str(new_at).replace("Z", "+00:00"))
            if parsed_new.tzinfo is None:
                parsed_new = parsed_new.replace(tzinfo=timezone.utc)
        except ValueError:
            problems.append(
                f"generated_at {new_at!r} is unparseable")
    else:
        problems.append("generated_at is missing")
    if parsed_new is not None:
        age = datetime.now(timezone.utc) - parsed_new
        if age < timedelta(hours=-1):
            problems.append(
                f"generated_at {new_at} is in the future — "
                "the export timestamp cannot be trusted")
        elif age > timedelta(hours=48):
            problems.append(
                f"generated_at {new_at} is more than 48h old — "
                "refresh before exporting")
    if existing:
        existing_table = _rows(existing.get("table"))
        existing_players = _rows(existing.get("players"))
        if len(table) < len(existing_table):
            problems.append(
                f"table shrank from {len(existing_table)} "
                f"to {len(table)} teams"
            )
        if existing_players and not players:
            problems.append("player pool is empty")
        elif len(players) < len(existing_players) // 2:
            # A pool that halves is a broken refresh, not a
            # smaller competition — it used to publish as long
            # as it was non-empty.
            problems.append(
                f"player pool shrank from "
                f"{len(existing_players)} to "
                f"{len(players)} players"
            )
        if existing.get("xi") and not payload.get("xi"):
            problems.append("best XI is missing")
        old_at = existing.get("generated_at")
        # Compare parsed times, not strings: lexical order
        # across timezone offsets calls newer data older.
        parsed_old = None
        if old_at:
            try:
                parsed_old = datetime.fromisoformat(
                    str(old_at).replace("Z", "+00:00"))
                if parsed_old.tzinfo is None:
                    parsed_old = parsed_old.replace(
                        tzinfo=timezone.utc)
            except ValueError:
                parsed_old = None
        if parsed_old is not None and (
                parsed_new is None or parsed_new < parsed_old):
            problems.append(
                f"data is older than the published export "
                f"({new_at or 'no timestamp'} < {old_at})"
            )
    elif not players:
        problems.append("player pool is empty")
    if not payload.get("xi"):
        # A first publish (or one over a corrupt predecessor)
        # with a table and a pool but no XI published an empty
        # headline XI; the shrink check above only fired when
        # the previous export had one.
        if "best XI is missing" not in problems:
            problems.append("best XI is missing")
    return problems


def export_payload(store, output_path):
    payload = build_payload(store)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    existing = None
    if output_path.exists():
        try:
            existing = json.loads(
                output_path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            existing = None
    problems = _payload_problems(payload, existing)
    if problems:
        raise ExportError(
            "refusing to overwrite "
            f"{output_path} with a broken export: "
            + "; ".join(problems)
        )
    # Write to a temp file in the same directory and rename, so
    # a crash mid-write never leaves a truncated data.json live.
    fd, tmp_name = tempfile.mkstemp(
        dir=output_path.parent, suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False,
                      allow_nan=False)
        os.replace(tmp_name, output_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return output_path, payload
