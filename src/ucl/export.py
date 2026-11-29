"""Export the latest table, projections and watch list to JSON for
the static GitHub Pages dashboard (docs/data.json)."""

import json
from pathlib import Path

from .form import form_string
from .elimination import team_status, zone_label

UCL = "uefa.champions"


def build_payload(store):
    from .picks import watch_list
    from .project import rank_players
    from .xi import FORMATIONS, alternates, best_xi, gameweek_clusters

    clusters = gameweek_clusters(store, count=4)
    current = clusters[0] if clusters else None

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
            }
        )

    def _xi_json(xi):
        if xi is None or xi.get("short"):
            return None
        return {
            "formation": xi["formation"],
            "label": xi["label"],
            "captain": xi["captain"],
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
