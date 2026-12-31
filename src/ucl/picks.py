"""Weekly players-to-watch list: the highest projected scorers for
the coming gameweek, with a one-line reason each."""

from .project import rank_players


def watch_list(store, limit=10):
    try:
        limit = max(0, int(limit))
    except (TypeError, ValueError, OverflowError):
        limit = 0
    if not limit:
        return []
    # Differentials: the best projected players OUTSIDE the
    # headline top 10, so the watch list adds information instead
    # of repeating the projections list verbatim.
    ranked_all = rank_players(store, limit=limit + 10)
    ranked = ranked_all[10:] if len(ranked_all) > 10 else ranked_all
    picks = []
    for entry in ranked:
        player = entry["player"]
        stats = entry["stats"]
        fixture = entry["fixture"]
        if fixture is None:
            continue
        if str(fixture["home_id"]) == str(player.get("team_id")):
            opponent = fixture["away_name"]
            venue = "home to"
        else:
            opponent = fixture["home_name"]
            venue = "away at"
        reasons = []
        def _count(key):
            import math

            try:
                value = float(stats.get(key) or 0)
            except (TypeError, ValueError):
                return 0
            # An infinite count crashed int() and took the
            # whole watch list with it.
            return int(value) if math.isfinite(value) and value > 0 else 0

        goals = _count("goals")
        assists = _count("assists")
        apps = _count("appearances")
        # Season totals, labelled as such: the ranking is by
        # per-90 projection, and an unlabelled total reads as
        # recent form.
        if goals >= 4:
            reasons.append(f"{goals} goals in {apps} UCL games this season")
        elif goals >= 2:
            reasons.append(f"{goals} goals in {apps} games this season")
        if assists >= 3:
            reasons.append(f"{assists} assists this season")
        if _count("shots_on_target"):
            reasons.append(
                f"{_count('shots_on_target')} shots on target"
            )
        reasons.append(f"{venue} {opponent}")
        participation = entry.get("participation") or {}
        if (
            participation.get("recent_games")
            and participation.get("recent_starts") is not None
            and participation["recent_starts"]
            / participation["recent_games"] <= 0.34
        ):
            reasons.append(
                "rotation risk — started "
                f"{participation['recent_starts']} of last "
                f"{participation['recent_games']} UCL games, "
                f"{participation['minutes']} minutes in "
                f"{participation['team_games']} team games"
            )
        if entry.get("injury_status") == "DOUBT":
            detail = entry.get("injury_detail") or "doubtful"
            reasons.append(f"doubtful — {detail}")
        picks.append(
            {
                "player": player,
                "team_name": entry["team_name"],
                "expected_points": entry["expected_points"],
                "reason": "; ".join(reasons),
                "injury_status": entry.get("injury_status"),
                "injury_detail": entry.get("injury_detail"),
            }
        )
    return picks[:limit]
