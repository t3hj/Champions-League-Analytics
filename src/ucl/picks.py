"""Weekly players-to-watch list: the highest projected scorers for
the coming gameweek, with a one-line reason each."""

from .models import canonical_id
from .project import rank_players


def watch_list(store, limit=10):
    if isinstance(limit, bool) or not isinstance(limit, int):
        return []
    limit = max(0, limit)
    if not limit:
        return []
    # Differentials: the best projected players OUTSIDE the
    # headline top 10, so the watch list adds information instead
    # of repeating the projections list verbatim.
    ranked_all = rank_players(store, limit=limit + 10)
    ranked = ranked_all[10:] if len(ranked_all) > 10 else ranked_all
    picks = []
    for entry in ranked:
        if not isinstance(entry, dict):
            continue
        player = entry.get("player")
        stats = entry.get("stats")
        fixture = entry.get("fixture")
        if not isinstance(player, dict) or not isinstance(stats, dict):
            continue
        if not isinstance(fixture, dict) or fixture is None:
            continue
        team = canonical_id(player.get("team_id"))
        if team is not None \
                and canonical_id(fixture.get("home_id")) == team:
            opponent = fixture.get("away_name") or "?"
            venue = "home to"
        elif team is not None \
                and canonical_id(fixture.get("away_id")) == team:
            opponent = fixture.get("home_name") or "?"
            venue = "away at"
        else:
            # Neither side is the player's club: the old else
            # labelled him away at a fixture he is not in.
            continue
        reasons = []
        def _count(key):
            return _count_value(stats.get(key))

        def _count_value(raw):
            import math

            if isinstance(raw, bool):
                return 0
            try:
                value = float(raw or 0)
            except (TypeError, ValueError, OverflowError):
                return 0
            # An infinite count crashed int() and took the
            # whole watch list with it.
            return (int(value) if math.isfinite(value)
                    and value > 0 and value.is_integer() else 0)

        goals = _count("goals")
        assists = _count("assists")
        apps = _count("appearances")
        # Season totals, labelled as such: the ranking is by
        # per-90 projection, and an unlabelled total reads as
        # recent form.
        # Goals with no appearances is a feed glitch, not
        # "4 goals in 0 games".
        if apps and goals >= 4:
            reasons.append(f"{goals} goals in {apps} UCL games this season")
        elif apps and goals >= 2:
            reasons.append(f"{goals} goals in {apps} games this season")
        # Assists/shots with no appearances are the same feed
        # glitch as goals with none; only goals were gated.
        if apps and assists >= 3:
            reasons.append(f"{assists} assists this season")
        if apps and _count("shots_on_target"):
            reasons.append(
                f"{_count('shots_on_target')} shots on target this season"
            )
        reasons.append(f"{venue} {opponent}")
        participation = entry.get("participation")
        if not isinstance(participation, dict):
            participation = {}
        # Participation figures are values, not stats keys:
        # passing them to _count looked the number up as a key
        # in stats, found nothing, and the rotation-risk reason
        # could never fire.
        recent_games = _count_value(participation.get("recent_games"))
        recent_starts = _count_value(participation.get("recent_starts"))
        if (recent_games and recent_starts <= recent_games
                and recent_starts / recent_games <= 0.34):
            reasons.append(
                "rotation risk — started "
                f"{recent_starts} of last "
                f"{recent_games} UCL games, "
                f"{_count_value(participation.get('minutes'))} minutes in "
                f"{_count_value(participation.get('team_games'))} team games"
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
