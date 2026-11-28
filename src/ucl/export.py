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

    payload = {
        "generated_at": store.get_meta("last_refresh"),
        "table": [],
        "watch": [],
        "projections": [],
    }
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
