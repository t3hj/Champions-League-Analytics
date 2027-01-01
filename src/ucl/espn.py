"""ESPN data client.

This is the ONLY module in the project that talks to ESPN's public API.
Everything else reads from the local SQLite cache (see store.py), so if
the data source ever needs to change, only this file changes.

ESPN's API is public and needs no key or account. It is unofficial and
undocumented, so responses are parsed defensively: missing fields fall
back to None instead of raising.
"""

import math

import requests

from .http_retry import fetch_json
from .models import canonical_id

SITE_BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
# Standings only work on the /apis/v2/ path, not /apis/site/v2/.
API_BASE = "https://site.api.espn.com/apis/v2/sports/soccer"
CORE_BASE = "https://sports.core.api.espn.com/v2/sports/soccer"

# 2026-27 season (ESPN uses the starting year as the season id).
SEASON = 2026

UCL = "uefa.champions"

# Domestic leagues of the UCL clubs, used for league-form lookups.
# Only slugs verified to work on ESPN's API are listed; a few smaller
# leagues (Azerbaijan, Hungary, Kazakhstan, Serbia, Croatia, Slovakia,
# Ukraine) have no working slug on this API, so clubs from those
# leagues show UCL form only.
DOMESTIC_LEAGUES = {
    "eng.1": "Premier League",
    "esp.1": "La Liga",
    "ger.1": "Bundesliga",
    "ita.1": "Serie A",
    "fra.1": "Ligue 1",
    "ned.1": "Eredivisie",
    "por.1": "Primeira Liga",
    "bel.1": "Belgian Pro League",
    "tur.1": "Super Lig",
    "sui.1": "Swiss Super League",
    "sco.1": "Scottish Premiership",
    "den.1": "Danish Superliga",
    "cze.1": "Czech First League",
    "gre.1": "Greek Super League",
    "nor.1": "Eliteserien",
    "cyp.1": "Cypriot First Division",
}

# Domestic cup competitions of the UCL clubs, used for all-competition
# form and player stats. Only slugs verified to work on ESPN's API are
# listed: the cups of Portugal, Belgium, Turkey, Switzerland, Scotland,
# Denmark, Czechia, Greece, Norway and Cyprus have no working slug on
# this API, so clubs from those countries show UCL + league data only.
# (Europa League is not listed: the 36 UCL clubs do not play in it
# this season.)
CUP_LEAGUES = {
    "eng.fa": "FA Cup",
    "eng.league_cup": "Carabao Cup",
    "esp.copa_del_rey": "Copa del Rey",
    "ger.dfb_pokal": "DFB-Pokal",
    "ita.coppa_italia": "Coppa Italia",
    "fra.coupe_de_france": "Coupe de France",
    "ned.cup": "KNVB Cup",
}

# All competitions a UCL club can appear in, for all-competition views.
ALL_COMPETITIONS = dict(DOMESTIC_LEAGUES)
ALL_COMPETITIONS.update(CUP_LEAGUES)

USER_AGENT = "Champions-League-Analytics/1.0 (contact: github.com/t3hj)"


def _whole_number(value):
    """A finite whole number from a feed value, or None. Booleans,
    fractions and infinities are corrupt data, not scores to
    truncate into plausible ones."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number != int(number):
        return None
    return int(number)


def _score_value(score):
    """ESPN returns a score as a plain string on the scoreboard and as a
    dict with a displayValue on team schedules. Normalise both to int.
    A negative, fractional or infinite score is missing data."""
    if isinstance(score, dict):
        score = score.get("displayValue", score.get("value"))
    value = _whole_number(score)
    return value if value is not None and 0 <= value <= 99 else None


def parse_team(raw):
    return {
        "espn_id": canonical_id(raw["id"]) or str(raw["id"]),
        "name": raw.get("displayName") or raw.get("name"),
        "abbreviation": raw.get("abbreviation"),
    }


def parse_standings_entry(raw):
    stats = {}
    for stat in raw.get("stats", []) or []:
        if isinstance(stat, dict) and stat.get("name") not in stats:
            stats[stat.get("name")] = stat.get("value")
    return {
        "espn_id": canonical_id(raw["team"]["id"]) or str(raw["team"]["id"]),
        "name": raw["team"].get("displayName") or raw["team"].get("name"),
        "abbreviation": raw["team"].get("abbreviation"),
        "rank": _as_int(stats.get("rank")),
        "played": _as_int(stats.get("gamesPlayed")),
        "wins": _as_int(stats.get("wins")),
        "draws": _as_int(stats.get("ties")),
        "losses": _as_int(stats.get("losses")),
        "goals_for": _as_int(stats.get("pointsFor")),
        "goals_against": _as_int(stats.get("pointsAgainst")),
        "goal_difference": _as_int(stats.get("pointDifferential")),
        "points": _as_int(stats.get("points")),
    }


def _as_int(value):
    return _whole_number(value)


def parse_event(raw, league):
    """Normalise a scoreboard/schedule event into a flat match dict."""
    comp = raw["competitions"][0]
    competitors = [
        c for c in comp["competitors"]
        if isinstance(c, dict) and isinstance(c.get("team"), dict)
        and c["team"].get("id") is not None
    ]
    home = next(
        (c for c in competitors if c.get("homeAway") == "home"),
        competitors[0] if competitors else None)
    away = next(
        (c for c in competitors
         if c.get("homeAway") == "away" and c is not home),
        next((c for c in competitors if c is not home), None))
    if home is None or away is None or \
            canonical_id(home["team"]["id"]) is not None and canonical_id(home["team"]["id"]) == canonical_id(away["team"]["id"]):
        # One competitor used to become both sides: a club
        # playing itself 1-1, counting in form and rates.
        raise ValueError("event does not carry two distinct teams")
    status = comp.get("status") if isinstance(comp, dict) else None
    status_type = status.get("type") if isinstance(status, dict) else None
    state = status_type.get("state") if isinstance(status_type, dict) else None
    if isinstance(state, str):
        state = state.strip().lower() or None
    # ESPN reports "0" as the score of unplayed matches; only finished
    # matches have a real scoreline.
    if state == "post":
        home_score = _score_value(home.get("score"))
        away_score = _score_value(away.get("score"))
    else:
        home_score = None
        away_score = None
    return {
        "espn_id": canonical_id(raw["id"]) or str(raw["id"]),
        "league": league,
        "date": raw.get("date"),
        "home_id": canonical_id(home["team"]["id"]) or str(home["team"]["id"]),
        "home_name": home["team"].get("displayName") or home["team"].get("name"),
        "home_score": home_score,
        "away_id": canonical_id(away["team"]["id"]) or str(away["team"]["id"]),
        "away_name": away["team"].get("displayName") or away["team"].get("name"),
        "away_score": away_score,
        "state": state,
        "round": (raw.get("seasonType").get("name")
                  if isinstance(raw.get("seasonType"), dict) else None),
    }


def parse_athlete(raw):
    position = raw.get("position")
    position = position if isinstance(position, dict) else {}
    team = raw.get("team")
    team_ref = team.get("$ref", "") if isinstance(team, dict) else ""
    if not isinstance(team_ref, str):
        team_ref = ""
    team_id = None
    if team_ref:
        last = team_ref.split("?")[0].rstrip("/").split("/")[-1]
        team_id = last if last.isdigit() else None
    return {
        "espn_id": canonical_id(raw["id"]) or str(raw["id"]),
        "name": raw.get("fullName") or raw.get("displayName"),
        "position": position.get("abbreviation"),
        "position_name": position.get("name"),
        "team_id": str(team_id) if team_id and team_id.isdigit() else None,
        "jersey": _whole_number(raw.get("jersey")),
        "age": _whole_number(raw.get("age")),
    }


def parse_athlete_season_stats(raw):
    """Flatten the rich season-total stat sheet (seasons/{y}/types/1/...) into
    one dict. Only the stats the app uses are kept."""
    wanted = {
        "totalGoals": "goals",
        "goalAssists": "assists",
        "totalShots": "shots",
        "shotsOnTarget": "shots_on_target",
        "attemptsInBox": "attempts_in_box",
        "bigChanceCreated": "big_chances_created",
        "bigChanceMissed": "big_chances_missed",
        "progressiveCarries": "progressive_carries",
        "touchesInOppBox": "touches_in_opp_box",
        "shotAssists": "shot_assists",
        "appearances": "appearances",
        "minutes": "minutes",
        "starts": "starts",
        "yellowCards": "yellow_cards",
        "redCards": "red_cards",
        "ownGoals": "own_goals",
        "passPct": "pass_pct",
        "recoveries": "recoveries",
        "cleanSheet": "clean_sheets",
        "saves": "saves",
        "goalsConceded": "goals_conceded",
        "penaltyKicksSaved": "penalties_saved",
        "penaltyKicksMissed": "penalties_missed",
        "penaltyKickGoals": "penalty_goals",
    }
    out = {}
    splits = raw.get("splits") if isinstance(raw, dict) else None
    categories = splits.get("categories") if isinstance(splits, dict) else None
    for category in categories if isinstance(categories, list) else []:
        if not isinstance(category, dict):
            continue
        stats = category.get("stats")
        for stat in stats if isinstance(stats, list) else []:
            if not isinstance(stat, dict):
                continue
            key = wanted.get(stat.get("name"))
            # First value wins: a later split category repeating
            # the stat at 0 wiped the season total it followed.
            if key is not None and key not in out:
                value = stat.get("value")
                if isinstance(value, bool):
                    continue
                try:
                    number = float(value)
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(number) and number >= 0:
                    out[key] = number
    return out


def parse_athlete_ids(page):
    """Athlete ids from a paginated athletes list (items are $refs)."""
    ids = []
    items = page.get("items") if isinstance(page, dict) else None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        ref = item.get("$ref", "")
        if not isinstance(ref, str):
            continue
        last = ref.split("?")[0].rstrip("/").split("/")[-1]
        if last.isdigit() and last not in ids:
            ids.append(last)
    return ids


def parse_roster_starts(summary):
    """Who started and who was on the bench, from a match summary's
    rosters. Each roster entry carries a `starter` flag per athlete.
    Returns a list of dicts with athlete_id, team_id and starter."""
    starts = []
    seen = set()
    rosters = summary.get("rosters") if isinstance(summary, dict) else None
    for roster in rosters if isinstance(rosters, list) else []:
        if not isinstance(roster, dict):
            continue
        team = roster.get("team")
        team = team if isinstance(team, dict) else {}
        team_id = canonical_id(team.get("id"))
        entries = roster.get("roster")
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            athlete = entry.get("athlete")
            athlete = athlete if isinstance(athlete, dict) else {}
            if not athlete.get("id"):
                continue
            key = (canonical_id(athlete["id"]), team_id)
            if key in seen:
                continue
            seen.add(key)
            # The string "false" is truthy: bool() started every
            # bench player whose flag arrived as text.
            flag = entry.get("starter")
            starter = flag is True or flag == 1 or (
                isinstance(flag, str)
                and flag.strip().lower() in ("true", "1", "yes"))
            starts.append(
                {
                    "athlete_id": canonical_id(athlete["id"]) or str(athlete["id"]),
                    "team_id": team_id,
                    "starter": starter,
                }
            )
    return starts


def parse_injuries(raw):
    """Normalise an ESPN injuries payload (league or team level) into
    a list of dicts. ESPN's injury lists are often empty even when
    players are known to be out — callers must treat an empty list as
    "no data", not "everyone is fit"."""
    injuries = []
    items = raw.get("injuries") if isinstance(raw, dict) else None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        athlete = item.get("athlete")
        athlete = athlete if isinstance(athlete, dict) else {}
        if not athlete.get("id"):
            continue
        injuries.append(
            {
                "athlete_id": canonical_id(athlete["id"]) or str(athlete["id"]),
                "name": athlete.get("displayName"),
                "status": item.get("status") or item.get("type") or "injured",
                "detail": item.get("details") or item.get("description") or "",
                "date": item.get("date"),
            }
        )
    return injuries


def parse_key_events(summary):
    """Per-player goal/assist/card involvement from a match summary.

    Goal events list the scorer first and the assister second; penalty
    goals list only the scorer. An own goal is not goal involvement
    for the player who scored it. Returns a list of dicts with
    athlete_id, name, event type ('goal', 'assist', 'yellow', 'red')
    and seq — the occurrence number of that event type for that
    player in this match, so a hat-trick is three goal rows, not
    one collapsed by the store's primary key."""
    events = []
    if not isinstance(summary, dict):
        return events
    key_events = summary.get("keyEvents")
    if not isinstance(key_events, list):
        return events
    counts = {}

    def add(athlete, event_type):
        if not isinstance(athlete, dict) or not athlete.get("id"):
            return
        key = (canonical_id(athlete["id"]), event_type)
        seq = counts.get(key, 0)
        counts[key] = seq + 1
        events.append({
            "athlete_id": canonical_id(athlete["id"]) or str(athlete["id"]),
            "name": athlete.get("displayName"),
            "event_type": event_type,
            "seq": seq,
        })

    def athlete_at(participants, index):
        if index >= len(participants):
            return None
        participant = participants[index]
        if not isinstance(participant, dict):
            return None
        return participant.get("athlete")

    for event in key_events:
        if not isinstance(event, dict):
            continue
        etype = (event.get("type") or {}).get("type", "") \
            if isinstance(event.get("type"), dict) else ""
        participants = event.get("participants")
        if not isinstance(participants, list):
            participants = []
        # Only a real true: the string "false" credited a goal.
        if event.get("scoringPlay") is True:
            if "own-goal" in str(etype) or "own_goal" in str(etype):
                continue
            # A shootout conversion is not a match goal (and
            # the next taker is not an assister): it credited
            # goal involvement, and an assist, for a penalty
            # that scores no fantasy points.
            if "shootout" in str(etype):
                continue
            scorer = athlete_at(participants, 0)
            add(scorer, "goal")
            assister = athlete_at(participants, 1)
            # Nobody assists their own goal.
            if not (isinstance(scorer, dict)
                    and isinstance(assister, dict)
                    and canonical_id(scorer.get("id")) is not None and canonical_id(scorer.get("id")) == canonical_id(assister.get("id"))):
                add(assister, "assist")
        elif etype == "yellow-card":
            add(athlete_at(participants, 0), "yellow")
        elif etype in ("red-card", "second-yellow"):
            add(athlete_at(participants, 0), "red")
    return events


class EspnClient:
    """Thin HTTP wrapper around ESPN's public soccer API."""

    def __init__(self, session=None, retries=3, timeout=20):
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.retries = retries
        self.timeout = timeout

    def _get(self, url):
        try:
            return fetch_json(
                self.session, url,
                timeout=self.timeout, retries=self.retries,
            )
        except (requests.RequestException, ValueError) as exc:
            raise RuntimeError(
                f"ESPN request failed: {url} ({exc})"
            ) from exc

    # -- league-level -------------------------------------------------
    def scoreboard(self, league, date=None):
        url = f"{SITE_BASE}/{league}/scoreboard"
        if date:
            url += f"?dates={date}"
        return self._get(url)

    def standings(self, league, season=SEASON):
        return self._get(f"{API_BASE}/{league}/standings?season={season}")

    def teams(self, league, season=SEASON):
        return self._get(f"{SITE_BASE}/{league}/teams?season={season}")

    def team_schedule(self, league, team_id, season=SEASON):
        return self._get(
            f"{SITE_BASE}/{league}/teams/{team_id}/schedule?season={season}"
        )

    def match_summary(self, league, event_id):
        return self._get(f"{SITE_BASE}/{league}/summary?event={event_id}")

    # -- injuries -----------------------------------------------------
    def league_injuries(self, league):
        """League-level injury list. Often returns an empty list even
        when players are out — see parse_injuries."""
        return self._get(f"{SITE_BASE}/{league}/injuries")

    def team_injuries(self, league, team_id):
        return self._get(
            f"{CORE_BASE}/leagues/{league}/teams/{team_id}/injuries"
        )

    # -- athletes -----------------------------------------------------
    def athletes_page(self, league, page=1, page_size=1000):
        return self._get(
            f"{CORE_BASE}/leagues/{league}/athletes"
            f"?limit={page_size}&page={page}"
        )

    def athlete(self, league, athlete_id):
        return self._get(
            f"{CORE_BASE}/leagues/{league}/athletes/{athlete_id}"
            "?lang=en&region=us"
        )

    def athlete_season_stats(self, league, athlete_id, season=SEASON):
        """Rich season-total stat sheet (includes assists and minutes,
        which the basic season-stats endpoint leaves out)."""
        return self._get(
            f"{CORE_BASE}/leagues/{league}/seasons/{season}/types/1"
            f"/athletes/{athlete_id}/statistics/0?lang=en&region=us"
        )

    def athlete_seasons_log(self, league, athlete_id):
        return self._get(
            f"{CORE_BASE}/leagues/{league}/athletes/{athlete_id}"
            "/statisticslog?lang=en&region=us"
        )
