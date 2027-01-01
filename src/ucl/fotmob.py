"""FotMob injury data — keyless, unofficial.

This is the ONLY module that talks to FotMob. Everything else
reads from the local SQLite cache (see store.py), so if the data
source ever needs to change, only this file changes.

FotMob's JSON endpoints are undocumented and keyless: no account,
no API key, no quota observed. One call lists all 36 Champions
League clubs (leagues?id=42); one call per club returns the squad
including the unavailable (injured/doubtful) players, each with a
fuzzy expected-return text ("Late January 2027", "About 1-2
weeks", "Doubtful", "Back in training"). The injury name and the
last-updated timestamp need one extra playerData call per injured
player.

Two honest caveats, recorded here so they are not forgotten:
- FotMob's terms prohibit automated or systematic retrieval, so
  this source sits behind the clean ones (API-Football when its
  key can see the season, the official FPL API for Premier League
  clubs) and any failure degrades gracefully: a failed FotMob
  fetch never breaks the refresh, it just leaves the previous
  injury data in place.
- Return dates are fuzzy words, never exact dates. They are stored
  verbatim and shown with the last-updated date, because an early
  estimate can be optimistic (FotMob said Kane would be back
  "Late January 2027" on 20 Nov; the club said about three months).
"""

import unicodedata

import requests

from .http_retry import fetch_json

BASE = "https://www.fotmob.com/api/data"

# FotMob league id for the UEFA Champions League.
UCL_LEAGUE_ID = 42

USER_AGENT = "Champions-League-Analytics/1.0 (contact: github.com/t3hj)"


class FotMobError(RuntimeError):
    """FotMob refused the request or returned something unusable."""


def _normalize(text):
    decomposed = unicodedata.normalize(
        "NFKD", text if isinstance(text, str) else "")
    return "".join(
        ch for ch in decomposed if not unicodedata.combining(ch)
    ).lower().strip()


def classify_return(expected_return):
    """Fuzzy expected-return text -> OUT or DOUBT.

    "Doubtful" and "Back in training" are doubts; everything else
    in the unavailable list is out. The text is never parsed into
    a date — it is stored verbatim by the caller."""
    text = expected_return.lower() \
        if isinstance(expected_return, str) else ""
    # "Not doubtful — out for the season" contains "doubt" and
    # read as a doubt, flattering a season-ending absence.
    negated = any(phrase in text for phrase in (
        "not doubtful", "no longer doubtful", "not a doubt",
        # "No longer in training — out" contains "training"
        # and read as a doubt the same way.
        "no longer in training", "not in training",
        "not training", "out of training"))
    if not negated and ("doubt" in text or "training" in text
                         # "Available"/"Fit" in the unavailable
                         # list is a contradiction, not an
                         # absence: it read as OUT.
                         or text.strip() in ("available", "fit",
                                             "fully fit")):
        return "DOUBT"
    return "OUT"


def parse_league_teams(raw):
    """The 36 Champions League clubs from a leagues payload:
    [{"fotmob_id": id, "name": name}]. The list lives at
    overview.matches.fixtureInfo.teams; if that path ever moves,
    fall back to the longest id+name "teams" list in the payload
    (a fixture's teams list has only two entries)."""
    try:
        teams = raw["overview"]["matches"]["fixtureInfo"]["teams"]
    except (KeyError, TypeError):
        teams = None
    if isinstance(teams, list) and teams:
        return _clean_team_list(teams)
    best = []
    for found in _find_team_lists(raw):
        if len(found) > len(best):
            best = found
    return _clean_team_list(best)


def _clean_team_list(teams):
    out = []
    for team in teams or []:
        if not isinstance(team, dict):
            continue
        if team.get("id") is None or not team.get("name"):
            continue
        out.append({"fotmob_id": team["id"], "name": team["name"]})
    return out


def _find_team_lists(node):
    """Every "teams" list of {id, name} dicts in a payload."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "teams" and isinstance(value, list):
                cleaned = _clean_team_list(value)
                if cleaned:
                    yield cleaned
            else:
                yield from _find_team_lists(value)
    elif isinstance(node, list):
        for item in node:
            yield from _find_team_lists(item)


def parse_unavailable(raw):
    """Unavailable (injured/doubtful) players from a team payload.

    Returns [{"fotmob_player_id", "name", "injury_id",
    "expected_return", "type"}]. The list lives at
    overview.lastLineupStats.unavailable; every "unavailable"
    list in the payload is collected, so a schema move does not
    silently lose players. Entries without a name or without an
    unavailability block are skipped."""
    found = []
    seen = set()
    for items in _find_unavailable_lists(raw):
        for entry in items:
            if not isinstance(entry, dict):
                continue
            player_id = entry.get("id")
            if player_id is None or player_id in seen:
                continue
            unavailability = entry.get("unavailability")
            if not isinstance(unavailability, dict) or not unavailability:
                # No unavailability block: the docstring always
                # said skip, but `or {}` waved the player in as
                # unavailable with no evidence.
                continue
            raw_name = entry.get("name")
            name = raw_name.strip() if isinstance(raw_name, str) else ""
            if not name:
                continue
            seen.add(player_id)
            found.append(
                {
                    "fotmob_player_id": player_id,
                    "name": name,
                    "injury_id": unavailability.get("injuryId"),
                    "expected_return": unavailability.get("expectedReturn"),
                    "type": unavailability.get("type"),
                }
            )
    return found


def _find_unavailable_lists(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "unavailable" and isinstance(value, list):
                yield value
            else:
                yield from _find_unavailable_lists(value)
    elif isinstance(node, list):
        for item in node:
            yield from _find_unavailable_lists(item)


def parse_player_data(raw):
    """Injury name, expected return and last-updated date from a
    playerData payload: {"injury_name", "expected_return",
    "last_updated"}. last_updated is a "YYYY-MM-DD" date string
    (the day FotMob last updated the injury), or None. Returns
    all-None when the player has no injury information."""
    info = raw.get("injuryInformation") if isinstance(raw, dict) else None
    if not isinstance(info, dict) or not info:
        return {
            "injury_name": None,
            "expected_return": None,
            "last_updated": None,
        }
    expected = info.get("expectedReturn")
    expected = expected if isinstance(expected, dict) else {}
    expected_return = (
        expected.get("expectedReturnFallback")
        or expected.get("expectedReturnDateParam")
    )
    updated = info.get("lastUpdated")
    last_updated = updated.get("utcTime") \
        if isinstance(updated, dict) else None
    if last_updated:
        last_updated = str(last_updated)[:10]
    return {
        "injury_name": info.get("name"),
        "expected_return": expected_return,
        "last_updated": last_updated,
    }


# FotMob team names that differ from ESPN's, after accent
# stripping: FotMob name -> ESPN name. Found by comparing the
# 36-club FotMob list against the cached ESPN names (28 Nov 2026).
TEAM_ALIASES = {
    "Bayern München": "Bayern Munich",
    "Bodø/Glimt": "Bodo/Glimt",
    "Feyenoord": "Feyenoord Rotterdam",
    "Inter": "Internazionale",
    "LASK": "LASK Linz",
    "Roma": "AS Roma",
    "Viking": "Viking FK",
}


def map_teams(fotmob_teams, espn_names):
    """Map FotMob clubs onto ESPN team names: {fotmob_id:
    espn_name}. Matches on the accent-stripped name, then on the
    alias table above. A FotMob club with no ESPN match is left
    out (its players cannot be matched safely) and reported by
    the caller."""
    by_normalized = {
        _normalize(name): name for name in espn_names
        if isinstance(name, str) and name.strip()
    }
    aliases = {_normalize(k): v for k, v in TEAM_ALIASES.items()}
    mapped = {}
    for team in fotmob_teams or []:
        if not isinstance(team, dict) \
                or not isinstance(team.get("name"), str) \
                or team.get("fotmob_id") in mapped:
            continue
        normalized = _normalize(team["name"])
        espn_name = by_normalized.get(normalized)
        if espn_name is None:
            espn_name = aliases.get(normalized)
        if espn_name is not None and espn_name in by_normalized.values():
            mapped[team["fotmob_id"]] = espn_name
    return mapped


class FotMobClient:
    """Thin HTTP wrapper around FotMob's keyless JSON endpoints."""

    def __init__(self, session=None, retries=3, timeout=20):
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.retries = retries
        self.timeout = timeout

    def _get(self, path, params=None):
        try:
            return fetch_json(
                self.session, f"{BASE}{path}", params=params or {},
                timeout=self.timeout, retries=self.retries,
            )
        except (requests.RequestException, ValueError) as exc:
            raise FotMobError(
                f"FotMob request failed: {path} ({exc})"
            ) from exc

    def league_teams(self, league=UCL_LEAGUE_ID):
        """All clubs in a league, in one request."""
        raw = self._get("/leagues", {"id": league})
        return parse_league_teams(raw)

    def team(self, team_id):
        """A club's full payload (squad, fixtures, unavailable)."""
        return self._get("/teams", {"id": team_id})

    def unavailable(self, team_id):
        """Unavailable players for one club, parsed."""
        return parse_unavailable(self.team(team_id))

    def player_data(self, player_id):
        """Injury name, expected return and last-updated date for
        one player, parsed."""
        raw = self._get("/playerData", {"id": player_id})
        return parse_player_data(raw)
