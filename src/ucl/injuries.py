"""Injury data refresh: map API-Football and FPL records onto the
ESPN players in the cache, and record what was actually fetched.

Matching is by name + team, accent-insensitive. A record that
cannot be matched to a cached player is reported (returned in the
unmatched list) rather than guessed at — a wrong match would bench
the wrong player.

Priority: API-Football covers every UCL club and wins where both
sources list a player; FPL covers Premier League clubs only and
fills the gaps. ESPN's own injury lists are kept as a third source
but never count as coverage (they are often empty even when players
are known to be out).
"""

import unicodedata
from datetime import datetime, timezone

from .api_football import SEASON as AF_SEASON
from .api_football import UCL_LEAGUE_ID
from .espn import UCL
from .fpl import TEAM_ALIASES


def _normalize(text):
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(
        ch for ch in decomposed if not unicodedata.combining(ch)
    ).lower().strip()


def _same_name(cached, query):
    """Exact match on the full name, or on the last name when the
    query is a single token (an FPL web name such as "Saka")."""
    cached_norm = _normalize(cached)
    query_norm = _normalize(query)
    if not cached_norm or not query_norm:
        return False
    if cached_norm == query_norm:
        return True
    if " " not in query_norm:
        parts = cached_norm.split()
        return bool(parts) and parts[-1] == query_norm
    return False


def _find_team(store, team_name):
    if not team_name:
        return None
    candidates = store.find_team(team_name)
    if candidates:
        return candidates[0]
    alias = TEAM_ALIASES.get(team_name)
    if alias:
        candidates = store.find_team(alias)
        if candidates:
            return candidates[0]
    return None


def _ucl_team_ids(store):
    """ESPN ids of the 36 UCL clubs. Matching is restricted to
    these: the cache also holds players whose team reference points
    at clubs outside the competition (stale transfers, cup
    opponents), and a name-only match to one of those would bench
    the wrong player."""
    from .espn import UCL

    return {t["espn_id"] for t in store.teams(UCL)}


def match_player(store, name, team_name, web_name=None):
    """ESPN player id for an injury record, or None if it cannot
    be matched unambiguously to a player at a UCL club.

    A last name alone never matches: FPL web names such as
    "Wright" or "Dominguez" would otherwise match a different
    player who happens to share the surname (Haji Wright is not
    James Wright; Nicolás Domínguez is not Jorge Domínguez). The
    full name must match, either on the confirmed team or uniquely
    among UCL players."""
    ucl_teams = _ucl_team_ids(store)
    team = _find_team(store, team_name) if team_name else None
    if team is not None and team["espn_id"] in ucl_teams:
        candidates = []
        for player in store.players_for_team(team["espn_id"]):
            if _same_name(player["name"], name) or (
                web_name and _same_name(player["name"], web_name)
            ):
                candidates.append(player["espn_id"])
        if len(candidates) == 1:
            return candidates[0]
        if candidates:
            return None
    # Fall back to a unique full-name match among UCL players.
    matches = [
        m["espn_id"] for m in store.find_player(name)
        if m.get("team_id") in ucl_teams
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def _format_return_date(return_date):
    if not return_date:
        return None
    try:
        parsed = datetime.fromisoformat(return_date)
        return parsed.strftime("%d %b %Y")
    except ValueError:
        return return_date


def refresh_api_football_injuries(store, client, enrich_return_dates=True):
    """Fetch UCL injuries from API-Football and store them.

    One request for the whole league. Returns a summary dict with
    counts and the unmatched records. Raises ApiFootballPlanError
    if the key's plan does not cover this season, and
    ApiFootballError for other API failures — the caller logs the
    failure and keeps the previous data (see cli.py).
    """
    updated = datetime.now(timezone.utc).isoformat()
    injuries = client.league_injuries(league=UCL_LEAGUE_ID, season=AF_SEASON)
    rows = []
    unmatched = []
    enriched = 0
    for injury in injuries:
        status = injury.get("status") or "DOUBT"
        return_date = None
        if enrich_return_dates and injury.get("api_football_player_id"):
            try:
                return_date = client.sidelined(
                    injury["api_football_player_id"]
                )
                if return_date:
                    enriched += 1
            except Exception:
                return_date = None
            if enriched >= 30:
                enrich_return_dates = False
        espn_id = match_player(
            store, injury["name"], injury.get("team_name")
        )
        if espn_id is None:
            unmatched.append(injury)
            continue
        detail = injury.get("injury_type") or "Injured"
        pretty_return = _format_return_date(return_date)
        if pretty_return:
            detail = f"{detail} — expected return {pretty_return}"
        rows.append(
            {
                "athlete_id": espn_id,
                "status": status,
                "detail": detail,
                "injury_type": injury.get("injury_type"),
                "return_date": return_date,
            }
        )
    store.upsert_injuries(rows, UCL, source="api-football", updated=updated)
    store.set_injury_coverage(
        f"league:{UCL}", "api-football", updated
    )
    return {
        "source": "api-football",
        "matched": len(rows),
        "unmatched": unmatched,
        "out": sum(1 for r in rows if r["status"] == "OUT"),
        "doubt": sum(1 for r in rows if r["status"] == "DOUBT"),
        "return_dates": enriched,
    }


def refresh_fpl_injuries(store, client):
    """Fetch Premier League injuries from the FPL bootstrap data
    and store them. Only clubs in the cache get coverage rows, so
    a player at a non-Premier League club is never marked
    AVAILABLE on the strength of FPL data. Returns a summary dict.
    """
    updated = datetime.now(timezone.utc).isoformat()
    injuries = client.injuries()
    rows = []
    unmatched = []
    covered_teams = set()
    ucl_teams = _ucl_team_ids(store)
    for injury in injuries:
        espn_id = match_player(
            store,
            injury["name"],
            injury.get("team_name"),
            web_name=injury.get("web_name"),
        )
        if espn_id is None:
            unmatched.append(injury)
            continue
        player = store.conn.execute(
            "SELECT team_id FROM players WHERE espn_id = ?",
            (str(espn_id),),
        ).fetchone()
        if player and player["team_id"] in ucl_teams:
            covered_teams.add(player["team_id"])
        rows.append(
            {
                "athlete_id": espn_id,
                "status": injury["status"],
                "detail": injury.get("detail")
                or injury.get("injury_type")
                or "Injured",
                "injury_type": injury.get("injury_type"),
                "return_date": injury.get("return_date"),
            }
        )
    store.upsert_injuries(rows, UCL, source="fpl", updated=updated)
    for team_id in sorted(covered_teams):
        store.set_injury_coverage(f"team:{team_id}", "fpl", updated)
    return {
        "source": "fpl",
        "matched": len(rows),
        "unmatched": unmatched,
        "out": sum(1 for r in rows if r["status"] == "OUT"),
        "doubt": sum(1 for r in rows if r["status"] == "DOUBT"),
        "covered_teams": len(covered_teams),
    }
