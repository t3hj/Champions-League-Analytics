"""Form calculations, built only from cached matches.

Form is always derived from results, never stored: last N finished
matches for a team, most recent last.
"""

from .models import Match, instant


_MATCH_FIELDS = (
    "espn_id", "league", "date", "home_id", "home_name",
    "home_score", "away_id", "away_name", "away_score",
    "state", "round",
)


def _match(row):
    """A Match from a cache row, or None. An extra column in
    the row crashed Match(**row) and took the form string with
    it; a non-dict row crashed .get the same way."""
    if not isinstance(row, dict):
        return None
    return Match(**{field: row.get(field) for field in _MATCH_FIELDS})


def _count(value):
    if isinstance(value, bool):
        return 0
    if isinstance(value, float):
        return int(value) if value.is_integer() else 0
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def _unique_matches(matches):
    """One row per match. A duplicated cache row counted the
    same win twice in the form string and listed the same
    meeting twice head-to-head. Identity is the ESPN id when
    carried, else the fixture itself."""
    seen = set()
    unique = []
    for m in matches or []:
        if not isinstance(m, dict):
            continue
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
    finished = []
    for row in _unique_matches(matches):
        match = _match(row)
        if match is not None and match.finished and str(team_id) in (
                str(match.home_id), str(match.away_id)):
            finished.append((row, match))
    # By moment, not by date text (see models.instant); undated
    # matches stay oldest, as the empty string sorted first.
    finished.sort(key=lambda pair: (
        instant(pair[0].get("date")) is not None,
        instant(pair[0].get("date")) or 0.0,
        str(pair[0].get("date") or "")))
    count = max(0, _count(count))
    if count <= 0:
        return []
    return [
        match.result_for(team_id)
        for _row, match in finished[-count:]
        if match.result_for(team_id)
    ]


def form_string(matches, team_id, count=5):
    """e.g. 'WWDLW' — most recent result last."""
    return "".join(last_results(matches, team_id, count)) or "-"


def head_to_head(matches, team_a_id, team_b_id):
    """Past meetings between two teams, oldest first, from cached
    matches. Each entry is a dict with date, scores and the winner."""
    if str(team_a_id) == str(team_b_id):
        return []
    meetings = []
    for m in _unique_matches(matches):
        match = _match(m)
        if match is None:
            continue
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
                "home_id": match.home_id,
                "away_id": match.away_id,
                "home_name": match.home_name,
                "home_score": match.home_score,
                "away_name": match.away_name,
                "away_score": match.away_score,
                "winner_id": winner,
            }
        )
    meetings.sort(key=lambda m: (
        instant(m.get("date")) is not None,
        instant(m.get("date")) or 0.0,
        str(m.get("date") or "")))
    return meetings
