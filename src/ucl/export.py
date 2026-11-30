"""Export the latest table, projections and watch list to JSON for
the static GitHub Pages dashboard (docs/data.json)."""

import json
from pathlib import Path

from .form import form_string
from .elimination import team_status, zone_label
from .points import CLEAN_SHEET_POINTS

UCL = "uefa.champions"


def build_payload(store):
    from .picks import watch_list
    from .project import rank_players
    from .scout import discipline, fixture_difficulty, injury_flag
    from .xi import FORMATIONS, alternates, best_xi, gameweek_clusters

    clusters = gameweek_clusters(store, count=4)
    current = clusters[0] if clusters else None

    # Dates of this matchday's Tue/Wed pair, for the per-day
    # captain picks on the dashboard. UCL matchdays are Tue/Wed
    # pairs; the earliest fixture date is Tuesday.
    if current is not None:
        dates = sorted(
            {
                (f.get("date") or "")[:10]
                for f in current["fixtures"]
                if f.get("date")
            }
        )
        matchday_dates = {
            "tue": dates[0] if dates else None,
            "wed": dates[1] if len(dates) > 1 else None,
        }
    else:
        matchday_dates = {"tue": None, "wed": None}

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
        fixtures_map[row.get("name") or "?"] = fixtures

    # Players ruled out by injury, joined to the player pool so
    # the dashboard can say why a name is missing instead of
    # silently dropping it. Ordered by goals + assists this
    # season, so the names a manager would actually miss (Kane,
    # Olise) come first, and capped at 15 — the rest are in the
    # store and the dashboard never shows more than a short list.
    ruled = []
    for (espn_id,) in store.conn.execute(
        "SELECT DISTINCT espn_id FROM injuries WHERE UPPER(status) = 'OUT'"
    ):
        flag = injury_flag(store, str(espn_id))
        if flag is None or flag["status"] != "OUT":
            continue
        player = store.conn.execute(
            "SELECT * FROM players WHERE espn_id = ?", (str(espn_id),)
        ).fetchone()
        if player is None:
            continue
        team = store.get_team(player["team_id"])
        stats = store.player_stats(str(espn_id)) or {}
        relevance = int(stats.get("goals") or 0) + int(
            stats.get("assists") or 0
        )
        ruled.append(
            (
                relevance,
                {
                    "player": player["name"],
                    "position": player["position"],
                    "team": team["name"] if team else "?",
                    "detail": flag["detail"],
                    "source": flag["source"],
                },
            )
        )
    ruled.sort(key=lambda t: (-t[0], t[1]["player"]))
    ruled_out = [entry for _, entry in ruled[:15]]

    def _enrich(entry):
        """Extra fields for a pool/projection entry: the fixture
        date (for the Tue/Wed split), the next-fixture difficulty
        score, the expected-points breakdown, discipline flags and,
        for goalkeepers and defenders, the clean-sheet
        probability."""
        fixture = entry.get("fixture") or {}
        breakdown = entry.get("breakdown") or {}
        pos = (entry["player"].get("position") or "").upper()
        next_fx = (fixtures_map.get(entry["team_name"]) or [None])[0]
        cs_prob = None
        if pos in ("G", "D") and "clean sheet" in breakdown:
            value = CLEAN_SHEET_POINTS.get(pos, 0)
            if value:
                cs_prob = round(breakdown["clean sheet"] / value, 2)
        disc = discipline(store, entry["player"]["espn_id"])
        return {
            "fixture_date": (fixture.get("date") or "")[:10] or None,
            "fixture_rating": next_fx["score"] if next_fx else None,
            "breakdown": {
                k: breakdown[k]
                for k in (
                    "appearance", "goals", "assists", "clean sheet", "saves",
                )
                if k in breakdown
            },
            "discipline": {
                "yellows": disc.get("yellow_cards", 0),
                "reds": disc.get("red_cards", 0),
                "risk": disc.get("risk"),
                "suspended": bool(disc.get("suspended")),
            },
            "clean_sheet_prob": cs_prob,
        }

    payload = {
        "generated_at": store.get_meta("last_refresh"),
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
        fixture_by_team = {}
        for fixture in current["fixtures"]:
            fixture_by_team[str(fixture["home_id"])] = fixture
            fixture_by_team[str(fixture["away_id"])] = fixture
        for entry in rank_players(
            store, limit=500, fixture_by_team=fixture_by_team
        ):
            player = entry["player"]
            fixture = entry["fixture"]
            if fixture is None:
                fixture_text = "-"
            elif str(fixture["home_id"]) == str(player.get("team_id")):
                fixture_text = f"vs {fixture['away_name']} (H)"
            else:
                fixture_text = f"at {fixture['home_name']} (A)"
            payload["players"].append(
                {
                    "player": player["name"],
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
        elif str(fixture["home_id"]) == str(player.get("team_id")):
            fixture_text = f"vs {fixture['away_name']} (H)"
        else:
            fixture_text = f"at {fixture['home_name']} (A)"
        payload["projections"].append(
            {
                "player": player["name"],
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
            "label": xi["label"],
            "captain": xi["captain"],
            "captains": xi.get("captains"),
            "total_points": xi["total_points"],
            "total_points_no_captain": xi["total_points_no_captain"],
            "players": [
                {
                    "player": slot["player"]["name"],
                    "position": slot["position"],
                    "team": slot["team_name"],
                    "x": slot["x"],
                    "y": slot["y"],
                    "expected_points": slot["expected_points"],
                    "reason": slot["reason"],
                    "captain": slot["captain"],
                }
                for slot in xi["players"]
            ],
        }

    for i in range(len(clusters)):
        by_formation = {}
        for formation in sorted(FORMATIONS):
            xi_json = _xi_json(best_xi(store, formation=formation, gameweek=i))
            if xi_json is not None:
                by_formation[formation] = xi_json
        if not by_formation:
            continue
        if i == 0:
            payload["xi"] = by_formation.get("4-3-3")
            payload["xi_by_formation"] = by_formation
            payload["alternates"] = alternates(store, gameweek=0)
        else:
            payload["upcoming_xi"].append(
                {
                    "label": clusters[i]["label"],
                    "formations": by_formation,
                    "alternates": alternates(store, gameweek=i),
                }
            )
    return payload


def export_payload(store, output_path):
    payload = build_payload(store)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    return output_path, payload
