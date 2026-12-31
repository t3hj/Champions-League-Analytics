"""API-Football client (api-sports.io) — injury data.

This is the ONLY module that talks to API-Football. Everything else
reads from the local SQLite cache (see store.py), so if the data
source ever needs to change, only this file changes.

Free plan: 100 requests/day, no card. Key from the API_FOOTBALL_KEY
environment variable only — the app never stores a key. Injuries are
fetched once per league+season (1 request per refresh), never per
player.

Free-plan caveat (verified in API-Football's own docs and in
independent live probes, 2026): the free tier does NOT cover the
current season. Season-scoped queries return HTTP 200 with an error
in the body, e.g. {"errors": {"plan": "Free plans do not have access
to this season, try from 2022 to 2024."}}. The client therefore
checks the `errors` field of every response and raises
ApiFootballPlanError for that case, so a refusal is never mistaken
for "no injuries". A paid key, or a free key once the season window
rolls forward, gets the data.

One untested loophole: /injuries with a `date` parameter does not
need a season (the docs only require season when league, team or
player is given). date_injuries() tries it — if a free key returns
real current-season injuries that way, API-Football becomes the
primary injury source. The refresh logs the probe outcome, so the
answer comes from the scheduled runner (this dev VM cannot reach
the API at all). A plan error from the date call means the loophole
is closed and the app falls back to FotMob/FPL.
"""

import os

import requests

from .http_retry import fetch_json

BASE = "https://v3.football.api-sports.io"

# API-Football league id for the UEFA Champions League.
UCL_LEAGUE_ID = 2
# 2026-27 season (API-Football uses the starting year).
SEASON = 2026

USER_AGENT = "Champions-League-Analytics/1.0 (contact: github.com/t3hj)"

# API-Football player "type" values, normalised to the app's
# statuses. Unknown types classify as None here and the caller
# stores them as DOUBT (flag the player rather than trust them).
_TYPE_TO_STATUS = {
    "injured": "OUT",
    "out": "OUT",
    "doubtful": "DOUBT",
    "doubt": "DOUBT",
    "questionable": "DOUBT",
    "suspended": "SUSPENDED",
}


class ApiFootballError(RuntimeError):
    """The API refused the request or returned something unusable."""


class ApiFootballPlanError(ApiFootballError):
    """The key's plan does not cover the requested season (free
    keys do not cover the current season)."""


def parse_errors(raw):
    """API-Football reports errors inside HTTP 200 bodies, as either
    a dict ({"plan": "..."}) or a list. Returns the first error
    message, or None."""
    if not isinstance(raw, dict):
        return "unusable API response (not an object)"
    errors = raw.get("errors")
    if not errors:
        return None
    if isinstance(errors, str):
        # A plain-string error used to fall through to None, so
        # a plan refusal read as "no injuries" — the exact
        # mistake this module exists to prevent.
        return errors
    if isinstance(errors, dict):
        for value in errors.values():
            if value:
                return str(value)
        return "unknown API error"
    if isinstance(errors, list):
        for item in errors:
            if item:
                return str(item)
        return None
    return str(errors)


def classify_type(raw_type):
    """Normalise an API-Football player type to OUT, DOUBT,
    SUSPENDED, or None (unknown/empty)."""
    if not raw_type:
        return None
    return _TYPE_TO_STATUS.get(str(raw_type).strip().lower())


def parse_injuries_response(raw):
    """Normalise an /injuries payload into a list of dicts.

    Each item: player (id, name, type, reason), team (id, name),
    fixture and league. The endpoint gives no expected return date
    — that comes from /sidelined (see parse_sidelined_response).
    """
    error = parse_errors(raw)
    if error:
        if "do not have access to this season" in error.lower():
            raise ApiFootballPlanError(error)
        raise ApiFootballError(error)
    injuries = []
    response = raw.get("response")
    for item in response if isinstance(response, list) else []:
        if not isinstance(item, dict):
            continue
        player = item.get("player")
        player = player if isinstance(player, dict) else {}
        team = item.get("team")
        team = team if isinstance(team, dict) else {}
        if not player.get("id") or not isinstance(player.get("name"), str) \
                or not player["name"].strip():
            continue
        injuries.append(
            {
                "api_football_player_id": player.get("id"),
                "name": player.get("name"),
                "type": player.get("type"),
                "injury_type": player.get("reason"),
                "team_id": team.get("id"),
                "team_name": team.get("name"),
                "status": classify_type(player.get("type")),
            }
        )
    return injuries


def parse_sidelined_response(raw, player_id=None):
    """Expected return date from a /sidelined payload, or None.

    /sidelined returns a player's absence history; the latest
    still-open entry (no end date yet, or the furthest end date)
    is the current absence. The response shape is per
    API-Football's docs: items carry "start" and "end" dates.
    Anything unexpected yields None — the caller treats a missing
    return date as unknown, never as fit.
    """
    error = parse_errors(raw)
    if error:
        raise ApiFootballError(error)
    from datetime import date as _date

    def _valid(value):
        if not isinstance(value, str):
            return None
        try:
            return _date.fromisoformat(value[:10]).isoformat()
        except ValueError:
            return None

    entries = raw.get("response")
    dated = []
    ends = []
    for item in entries if isinstance(entries, list) else []:
        if not isinstance(item, dict):
            continue
        start, end = _valid(item.get("start")), _valid(item.get("end"))
        if start:
            dated.append((start, end))
        elif end:
            ends.append(end)
    if dated:
        # The latest absence decides. An old still-open entry
        # used to veto the current absence's return date, and a
        # corrupt "9999-99-99" end won every comparison.
        _start, end = max(dated)
        return end
    return max(ends) if ends else None


class ApiFootballClient:
    """Thin HTTP wrapper around API-Football v3."""

    def __init__(self, api_key=None, session=None, retries=3, timeout=20):
        key = api_key or os.environ.get("API_FOOTBALL_KEY")
        if not key:
            raise ValueError(
                "No API-Football key: set the API_FOOTBALL_KEY "
                "environment variable (free key from "
                "https://dashboard.api-football.com/register)."
            )
        self.api_key = key
        self.session = session or requests.Session()
        self.session.headers.update(
            {"x-apisports-key": key, "User-Agent": USER_AGENT}
        )
        self.retries = retries
        self.timeout = timeout

    def _get(self, path, params=None):
        try:
            return fetch_json(
                self.session, f"{BASE}{path}", params=params or {},
                timeout=self.timeout, retries=self.retries,
            )
        except (requests.RequestException, ValueError) as exc:
            raise ApiFootballError(
                f"API-Football request failed: {path} ({exc})"
            ) from exc

    def league_injuries(self, league=UCL_LEAGUE_ID, season=SEASON):
        """All currently injured/doubtful players in a league, in
        one request. Returns the parsed list (see
        parse_injuries_response)."""
        raw = self._get("/injuries", {"league": league, "season": season})
        return parse_injuries_response(raw)

    def date_injuries(self, date):
        """Injuries on one date, with NO season parameter.

        The docs only require a season when league, team or player
        is given, so a date-only call may slip past the free plan's
        season window — that is the loophole this probes. `date`
        is a "YYYY-MM-DD" string or a date object. Returns the
        parsed list; raises ApiFootballPlanError when the plan
        refuses (the loophole is closed) and ApiFootballError for
        other failures. An empty list with no error is a real
        answer too — it means the API returned no injuries for
        that date — so callers must not mistake it for a refusal,
        only for an unlikely one (there are always injuries
        somewhere; the refresh treats an empty date result as
        suspicious rather than as proof of fitness)."""
        if hasattr(date, "isoformat"):
            date = date.isoformat()
        raw = self._get("/injuries", {"date": date})
        return parse_injuries_response(raw)

    def sidelined(self, player_id):
        """A player's absence history; returns the expected return
        date of the current absence, or None."""
        raw = self._get("/sidelined", {"player": player_id})
        return parse_sidelined_response(raw, player_id)

    def status(self):
        """Account status (does not count against the daily quota)."""
        return self._get("/status")
