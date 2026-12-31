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
from datetime import date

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
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

_RETURN_RE = re.compile(
    r"Expected back (\d{1,2}) ([A-Za-z]{3,9})(?: (\d{4}))?",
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
    day = int(match.group(1))
    month = _MONTHS.get(match.group(2)[:3].lower())
    if not month:
        return None
    today = today or date.today()
    if match.group(3):
        try:
            return date(int(match.group(3)), month, day).isoformat()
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
    if status == "i":
        return "OUT"
    if status == "d":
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
    teams = {
        t["id"]: t.get("name")
        for t in raw.get("teams", []) or []
        if isinstance(t, dict) and t.get("id") is not None
    }
    injuries = []
    for element in raw.get("elements", []) or []:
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
        injuries.append(
            {
                "name": name,
                "web_name": element.get("web_name"),
                "team_name": teams.get(element.get("team")),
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
