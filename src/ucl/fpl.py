"""Fantasy Premier League bootstrap data — keyless injury fallback.

Covers Premier League players only, so it is a partial source: it
can flag injured or doubtful players at the six Premier League
clubs in the Champions League, and says nothing about anyone else.
It sits BEHIND API-Football (which covers every club) and is only
used where API-Football has no record.

No key or account: the bootstrap endpoint is public and free.
It is fetched once per refresh (1 request), never per player.

FPL element fields used:
- status: 'a' available, 'd' doubtful, 'i' injured, 's' suspended,
  'u' unavailable, 'n' not in squad. Only 'i' and 'd' are injuries;
  'u'/'n' cover loans and transfers, so they are skipped.
- news: free text such as "Thigh injury - Expected back 20 Dec"
  or "Hamstring injury - Unknown return date". The part before
  " - " is the injury type; "Expected back <date>" is the return
  date where given.
- chance_of_playing_next_round: 0/25/50/75/100 (or None).
"""

import re
from datetime import date, datetime

import requests

from .http_retry import fetch_json

BOOTSTRAP_URL = "https://fantasy.premierleague.com/api/bootstrap-static/"

USER_AGENT = "Champions-League-Analytics/1.0 (contact: github.com/t3hj)"

# FPL team names that differ from ESPN's names.
TEAM_ALIASES = {
    "Man City": "Manchester City",
    "Spurs": "Tottenham Hotspur",
    "Newcastle": "Newcastle United",
    "Forest": "Nottingham Forest",
    "Wolves": "Wolverhampton Wanderers",
    "Brighton": "Brighton & Hove Albion",
    "Leeds": "Leeds United",
    "West Ham": "West Ham United",
}

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2,
    "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
    "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

# "Expected back 20th Dec", "Expected back Dec 20",
# "Expected return 20 Dec" and an ISO date are the same
# return written the other ways feeds write it; only the
# bare day-month form parsed, so the rest showed no date.
_RETURN_RE = re.compile(
    r"(?:Expected (?:back|return)|Due back|Return date:?)\s+"
    r"(?:([0-9]{1,2})(?:st|nd|rd|th)? ([A-Za-z]{3,9})"
    r"|([A-Za-z]{3,9}) ([0-9]{1,2})(?:st|nd|rd|th)?"
    r"|([0-9]{4})-([0-9]{1,2})-([0-9]{1,2}))"
    r"(?:,? ([0-9]{4}))?",
    re.IGNORECASE,
)


def parse_expected_return(news, today=None):
    """Expected return date from FPL news text, as "YYYY-MM-DD",
    or None. "Expected back 20 Dec" with no year means the next
    20 December from today."""
    if not isinstance(news, str) or not news:
        return None
    match = _RETURN_RE.search(news)
    if not match:
        return None
    # "Not expected back 20 Dec" is the opposite of a return
    # date; the bare regex read it as one.
    prefix = news[:match.start()].strip().lower()
    if prefix.endswith(("not", "n't", "never", "no longer")):
        return None
    if match.group(5):
        try:
            return date(int(match.group(5)), int(match.group(6)),
                        int(match.group(7))).isoformat()
        except ValueError:
            return None
    day = int(match.group(1) or match.group(4))
    # Whole month names only: "20 Decemberish" and "20 Decx"
    # parsed as December by their first three letters.
    month = _MONTHS.get(
        (match.group(2) or match.group(3)).lower())
    if not month:
        return None
    if isinstance(today, datetime):
        today = today.date()
    if not isinstance(today, date):
        today = date.today()
    if match.group(8):
        try:
            return date(int(match.group(8)), month, day).isoformat()
        except ValueError:
            return None
    # No year: the next such date from today. "20 Dec" in
    # November means this December; in January, next December.
    # 29 Feb only exists in leap years — the next one can be
    # nearly four years out, and returning None dropped the
    # return date entirely.
    for year in range(today.year, today.year + 5):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if candidate >= today:
            return candidate.isoformat()
    return None


def parse_injury_news(news, today=None):
    """Split FPL news text into (injury_type, expected_return).
    "Thigh injury - Expected back 20 Dec" -> ("Thigh injury",
    "2026-12-20"). `today` is injectable for tests."""
    if not isinstance(news, str) or not news:
        return None, None
    injury_type = news.split(" - ")[0].strip() or None
    return injury_type, parse_expected_return(news, today=today)


def classify_status(status, chance_next=None):
    """FPL status -> OUT / DOUBT / None. Only genuine injury
    statuses count: 'i' is out, 'd' is a doubt. Suspended,
    unavailable and not-in-squad are not injuries."""
    if not isinstance(status, str):
        return None
    status = status.strip().lower()
    if status == "i":
        return "OUT"
    if status == "d":
        # A doubt with a published 0% chance is out, not a
        # coin flip the projection discounts by a flat factor.
        if (not isinstance(chance_next, bool)
                and isinstance(chance_next, (int, float))
                and chance_next == 0):
            return "OUT"
        return "DOUBT"
    return None


def parse_bootstrap(raw, today=None):
    """Normalise an FPL bootstrap payload into injury records:
    one per element with status 'i' or 'd'. Each record has the
    player's name, FPL team name, status, injury type and expected
    return date (where the news text gives one). `today` is
    injectable for tests."""
    if not isinstance(raw, dict):
        return []
    teams = {}
    raw_teams = raw.get("teams")
    for team in raw_teams if isinstance(raw_teams, list) else []:
        if not isinstance(team, dict):
            continue
        team_id = team.get("id")
        # An unhashable id crashed the dict build; a boolean
        # id aliased team 1.
        if isinstance(team_id, bool) or not isinstance(
                team_id, (int, str)):
            continue
        name = team.get("name")
        teams.setdefault(
            team_id, name if isinstance(name, str) else None)
    injuries = []
    seen = set()
    raw_elements = raw.get("elements")
    for element in raw_elements if isinstance(raw_elements, list) else []:
        if not isinstance(element, dict):
            continue
        status = classify_status(
            element.get("status"),
            element.get("chance_of_playing_next_round"),
        )
        if status is None:
            continue
        first = element.get("first_name")
        second = element.get("second_name")
        first = first.strip() if isinstance(first, str) else ""
        second = second.strip() if isinstance(second, str) else ""
        name = f"{first} {second}".strip()
        if not name:
            continue
        news = element.get("news")
        news = news if isinstance(news, str) else ""
        injury_type, return_date = parse_injury_news(news, today=today)
        team_id = element.get("team")
        team_name = (teams.get(team_id)
                     if isinstance(team_id, (int, str))
                     and not isinstance(team_id, bool) else None)
        # A duplicated element row listed the same injury
        # twice.
        identity = (name, team_name, status)
        if identity in seen:
            continue
        seen.add(identity)
        web_name = element.get("web_name")
        injuries.append(
            {
                "name": name,
                "web_name": web_name if isinstance(web_name, str) else None,
                "team_name": team_name,
                "status": status,
                "injury_type": injury_type,
                "return_date": return_date,
                "detail": news or None,
            }
        )
    return injuries


class FplClient:
    """Thin HTTP wrapper around the FPL bootstrap endpoint."""

    def __init__(self, session=None, retries=3, timeout=20):
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.retries = retries
        self.timeout = timeout

    def bootstrap(self):
        """The full bootstrap payload (players, teams, gameweeks)."""
        try:
            return fetch_json(
                self.session, BOOTSTRAP_URL,
                timeout=self.timeout, retries=self.retries,
            )
        except (requests.RequestException, ValueError) as exc:
            raise RuntimeError(
                f"FPL request failed: {BOOTSTRAP_URL} ({exc})"
            ) from exc

    def injuries(self):
        """Injury records for Premier League players (see
        parse_bootstrap)."""
        return parse_bootstrap(self.bootstrap())
