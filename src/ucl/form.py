"""Form calculations, built only from cached matches.

Form is always derived from results, never stored: last N finished
matches for a team, most recent last.
"""

from .models import Match


def _unique_matches(matches):
    """One row per match. A duplicated cache row counted the
    same win twice in the form string and listed the same
    meeting twice head-to-head. Identity is the ESPN id when
    carried, else the fixture itself."""
    seen = set()
    unique = []
    for m in matches:
        espn_id = m.get("espn_id")
        identity = (
            ("id", str(espn_id)) if espn_id
            else ("fixture", m.get("date"), str(m.get("home_id")),
                  str(m.get("away_id"))))
        if identity in seen:
            continue
        seen.add(identity)
        unique.append(m)
    return unique


def last_results(matches, team_id, count=5):
    """List of 'W'/'D'/'L' for the team's most recent finished matches,
    oldest first."""
    finished = [
        m for m in _unique_matches(matches)
        if Match(**m).finished
        and str(team_id) in (str(Match(**m).home_id), str(Match(**m).away_id))
    ]
    finished.sort(key=lambda m: m.get("date") or "")
    try:
        count = max(0, int(count))
    except (TypeError, ValueError, OverflowError):
        count = 0
    if count <= 0:
        return []
    return [
        Match(**m).result_for(team_id)
        for m in finished[-count:]
        if Match(**m).result_for(team_id)
    ]


def form_string(matches, team_id, count=5):
    """e.g. 'WWDLW' — most recent result last."""
    return "".join(last_results(matches, team_id, count)) or "-"


def head_to_head(matches, team_a_id, team_b_id):
    """Past meetings between two teams, oldest first, from cached
    matches. Each entry is a dict with date, scores and the winner."""
    meetings = []
    for m in _unique_matches(matches):
        match = Match(**m)
        pair = {str(match.home_id), str(match.away_id)}
        if pair != {str(team_a_id), str(team_b_id)}:
            continue
        if not match.finished:
            continue
        if match.home_score > match.away_score:
            winner = match.home_id
        elif match.away_score > match.home_score:
            winner = match.away_id
        else:
            winner = None
        meetings.append(
            {
                "espn_id": match.espn_id,
                "date": match.date,
                "home_name": match.home_name,
                "home_score": match.home_score,
                "away_name": match.away_name,
                "away_score": match.away_score,
                "winner_id": winner,
            }
        )
    meetings.sort(key=lambda m: m.get("date") or "")
    return meetings
