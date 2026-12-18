"""Injury data refresh: map API-Football, FotMob and FPL records
onto the ESPN players in the cache, and record what was actually
fetched.

Matching is by name + team, accent-insensitive. A record that
cannot be matched to a cached player is reported (returned in the
unmatched list) rather than guessed at — a wrong match would bench
the wrong player.

Priority: API-Football first, but only when its `?date=` probe
returns real current-season injuries (the free plan does not
cover season-scoped queries). Then FotMob for every club, except
Premier League clubs, where FPL wins (it has exact return dates
and chance-of-playing percentages). ESPN's own injury lists are
kept as a last source but never count as coverage (they are often
empty even when players are known to be out).
"""

import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date as _date
from datetime import datetime, timezone

from .api_football import SEASON as AF_SEASON
from .api_football import UCL_LEAGUE_ID
from .espn import UCL
from .fotmob import FotMobError, classify_return, map_teams
from .fpl import TEAM_ALIASES


def _normalize(text):
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(
        ch for ch in decomposed if not unicodedata.combining(ch)
    ).lower().strip()


def _same_name(cached, query):
    """Exact match on the full name, on the last name when the
    query is a single token (an FPL web name such as "Saka"), or
    on initial + surname (API-Football lists e.g. "B. Saka").
    Callers only use the looser forms on a confirmed team and
    require a unique candidate, so they cannot bench a namesake."""
    cached_norm = _normalize(cached)
    query_norm = _normalize(query)
    if not cached_norm or not query_norm:
        return False
    if cached_norm == query_norm:
        return True
    cached_parts = cached_norm.split()
    query_parts = query_norm.split()
    if len(query_parts) == 1:
        return bool(cached_parts) and cached_parts[-1] == query_norm
    initial = query_parts[0].rstrip(".")
    if len(initial) == 1 and len(cached_parts) > 1:
        return (
            cached_parts[0].startswith(initial)
            and cached_parts[1:] == query_parts[1:]
        )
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


def _af_rows(store, injuries, enrich_return_dates=False, client=None):
    """Match API-Football injury records onto cached players and
    build store rows. Returns (rows, unmatched, enriched). Return
    dates come from /sidelined only when enrich_return_dates is
    set (disabled while on the free plan — see the refresh)."""
    rows = []
    unmatched = []
    enriched = 0
    for injury in injuries:
        status = injury.get("status") or "DOUBT"
        return_date = None
        if (
            enrich_return_dates
            and client is not None
            and injury.get("api_football_player_id")
        ):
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
    return rows, unmatched, enriched


def probe_api_football_date(store, client, date=None):
    """Try the /injuries?date= loophole: a date-only call needs
    no season, so a free key may return current-season injuries
    even though season-scoped queries are refused.

    Returns a summary dict with a "probe" key: "ok" (real injuries
    stored as source api-football, no return-date enrichment),
    "empty" (the API answered but listed nobody — suspicious, not
    proof of fitness, nothing stored) or "plan_error" (the
    loophole is closed, nothing stored). Raises ApiFootballError
    for other failures so the caller can fall back to the
    season-scoped call. The outcome is recorded in the
    injuries_api_football_date_probe meta key, so the scheduled
    runner's logs show which it was."""
    from .api_football import ApiFootballPlanError

    probe_date = date or _date.today().isoformat()
    updated = datetime.now(timezone.utc).isoformat()
    try:
        injuries = client.date_injuries(probe_date)
    except ApiFootballPlanError as exc:
        store.set_meta("injuries_api_football_date_probe", "plan_error")
        return {
            "source": "api-football",
            "via": "date-probe",
            "probe": "plan_error",
            "error": str(exc),
            "matched": 0,
            "unmatched": [],
            "out": 0,
            "doubt": 0,
        }
    if not injuries:
        store.set_meta("injuries_api_football_date_probe", "empty")
        return {
            "source": "api-football",
            "via": "date-probe",
            "probe": "empty",
            "matched": 0,
            "unmatched": [],
            "out": 0,
            "doubt": 0,
        }
    rows, unmatched, _enriched = _af_rows(store, injuries)
    if not rows:
        # The feed listed players but none matched the cache
        # (cold cache, or names moved): storing the empty result
        # would wipe the previous rows. Keep them instead.
        store.set_meta("injuries_api_football_date_probe", "unmatched")
        return {
            "source": "api-football",
            "via": "date-probe",
            "probe": "unmatched",
            "matched": 0,
            "unmatched": unmatched,
            "out": 0,
            "doubt": 0,
        }
    store.upsert_injuries(rows, UCL, source="api-football", updated=updated)
    store.set_injury_coverage(f"league:{UCL}", "api-football", updated)
    store.set_meta("injuries_api_football_date_probe", "ok")
    return {
        "source": "api-football",
        "via": "date-probe",
        "probe": "ok",
        "matched": len(rows),
        "unmatched": unmatched,
        "out": sum(1 for r in rows if r["status"] == "OUT"),
        "doubt": sum(1 for r in rows if r["status"] == "DOUBT"),
    }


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
    rows, unmatched, enriched = _af_rows(
        store, injuries, enrich_return_dates, client
    )
    if injuries and not rows:
        # Listed players, matched none: keep the previous rows
        # rather than wiping them with an empty result.
        return {
            "source": "api-football",
            "matched": 0,
            "unmatched": unmatched,
            "out": 0,
            "doubt": 0,
            "return_dates": enriched,
            "kept_previous": True,
        }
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


def _fotmob_detail(entry, info):
    """Detail line for a FotMob injury row. The fuzzy expected
    return is stored VERBATIM — never parsed into a date — and
    shown with the day FotMob last updated it, because an early
    estimate can be optimistic."""
    name = (info or {}).get("injury_name")
    expected = entry.get("expected_return") or (info or {}).get(
        "expected_return"
    )
    last_updated = (info or {}).get("last_updated")
    parts = []
    if name:
        parts.append(name)
    if expected:
        parts.append(f"expected return {expected}")
    detail = " — ".join(parts) if parts else "Injured"
    if last_updated:
        pretty = _format_return_date(last_updated)
        detail += f" (last updated {pretty})"
    return detail


def refresh_fotmob_injuries(store, client, enrich_names=True,
                            max_enrich=200):
    """Fetch injuries for all 36 UCL clubs from FotMob and store
    them. One call lists the clubs, one per club lists its
    unavailable players, and one playerData call per matched
    injured player adds the injury name and last-updated date.

    Returns a summary dict. A failed fetch for one club is logged
    in the summary and skipped — the other clubs still refresh.
    If FotMob answers but lists nobody at all across the 36 clubs
    (impossible in reality), nothing is stored and no coverage is
    claimed: the previous data stays and players show NO DATA
    rather than AVAILABLE. Raises FotMobError only when the club
    list itself cannot be fetched — the caller logs the failure
    and keeps the previous data (see cli.py)."""
    updated = datetime.now(timezone.utc).isoformat()
    fotmob_teams = client.league_teams()
    espn_names = [t["name"] for t in store.teams(UCL)]
    team_map = map_teams(fotmob_teams, espn_names)
    unmapped = [
        t["name"] for t in fotmob_teams
        if t["fotmob_id"] not in team_map
    ]

    def _fetch(team_id):
        try:
            return team_id, client.unavailable(team_id)
        except FotMobError:
            return team_id, None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_fetch, sorted(team_map)))
    unavailable = []
    failed_teams = []
    for team_id, entries in results:
        if entries is None:
            failed_teams.append(team_map[team_id])
            continue
        for entry in entries:
            unavailable.append((team_map[team_id], entry))
    if not unavailable:
        return {
            "source": "fotmob",
            "matched": 0,
            "unmatched": [],
            "out": 0,
            "doubt": 0,
            "covered_teams": 0,
            "enriched": 0,
            "failed_teams": failed_teams,
            "unmapped_teams": unmapped,
            # No injuries at all across 36 clubs is impossible —
            # the feed is broken, not the players are all fit.
            "suspicious_empty": not failed_teams,
        }

    matched = []
    unmatched = []
    for espn_team_name, entry in unavailable:
        espn_id = match_player(store, entry["name"], espn_team_name)
        if espn_id is None:
            unmatched.append(entry)
            continue
        matched.append((espn_id, entry))

    details = {}
    if enrich_names and matched:
        def _fetch_detail(item):
            _espn_id, entry = item
            try:
                return (
                    entry["fotmob_player_id"],
                    client.player_data(entry["fotmob_player_id"]),
                )
            except FotMobError:
                return entry["fotmob_player_id"], None

        with ThreadPoolExecutor(max_workers=8) as pool:
            for player_id, info in pool.map(
                _fetch_detail, matched[:max_enrich]
            ):
                if info:
                    details[player_id] = info

    if not matched:
        # Clubs listed unavailable players but none matched the
        # cache: keep the previous rows and coverage.
        return {
            "source": "fotmob",
            "matched": 0,
            "unmatched": unmatched,
            "out": 0,
            "doubt": 0,
            "covered_teams": 0,
            "enriched": 0,
            "failed_teams": failed_teams,
            "unmapped_teams": unmapped,
            "suspicious_empty": False,
            "kept_previous": True,
        }
    rows = []
    for espn_id, entry in matched:
        info = details.get(entry["fotmob_player_id"]) or {}
        rows.append(
            {
                "athlete_id": espn_id,
                "status": classify_return(entry.get("expected_return")),
                "detail": _fotmob_detail(entry, info),
                "injury_type": info.get("injury_name"),
                # Fuzzy text is never a date.
                "return_date": None,
            }
        )
    store.upsert_injuries(rows, UCL, source="fotmob", updated=updated)
    store.set_injury_coverage(f"league:{UCL}", "fotmob", updated)
    return {
        "source": "fotmob",
        "matched": len(rows),
        "unmatched": unmatched,
        "out": sum(1 for r in rows if r["status"] == "OUT"),
        "doubt": sum(1 for r in rows if r["status"] == "DOUBT"),
        "covered_teams": len(team_map),
        "enriched": len(details),
        "failed_teams": failed_teams,
        "unmapped_teams": unmapped,
        "suspicious_empty": False,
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
    if injuries and not rows:
        # FPL listed injured players but none matched the cache
        # (the cold-cache case): storing the empty result would
        # wipe the previous FPL rows. Keep them, claim no fresh
        # coverage, and let the caller report that nothing landed.
        return {
            "source": "fpl",
            "matched": 0,
            "unmatched": unmatched,
            "out": 0,
            "doubt": 0,
            "covered_teams": 0,
            "kept_previous": True,
        }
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
