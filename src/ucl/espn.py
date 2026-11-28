"""ESPN data client.

This is the ONLY module in the project that talks to ESPN's public API.
Everything else reads from the local SQLite cache (see store.py), so if
the data source ever needs to change, only this file changes.

ESPN's API is public and needs no key or account. It is unofficial and
undocumented, so responses are parsed defensively: missing fields fall
back to None instead of raising.
"""

import time

import requests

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


def _score_value(score):
    """ESPN returns a score as a plain string on the scoreboard and as a
    dict with a displayValue on team schedules. Normalise both to int."""
    if score is None:
        return None
    if isinstance(score, dict):
        value = score.get("displayValue", score.get("value"))
        if value is None:
            return None
        return int(float(value))
    return int(float(score))


def parse_team(raw):
    return {
        "espn_id": str(raw["id"]),
        "name": raw.get("displayName") or raw.get("name"),
        "abbreviation": raw.get("abbreviation"),
    }


def parse_standings_entry(raw):
    stats = {s["name"]: s.get("value") for s in raw.get("stats", [])}
    return {
        "espn_id": str(raw["team"]["id"]),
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
    if value is None:
        return None
    return int(value)


def parse_event(raw, league):
    """Normalise a scoreboard/schedule event into a flat match dict."""
    comp = raw["competitions"][0]
    competitors = comp["competitors"]
    home = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
    away = next((c for c in competitors if c.get("homeAway") == "away"), competitors[-1])
    state = comp.get("status", {}).get("type", {}).get("state")
    # ESPN reports "0" as the score of unplayed matches; only finished
    # matches have a real scoreline.
    if state == "post":
        home_score = _score_value(home.get("score"))
        away_score = _score_value(away.get("score"))
    else:
        home_score = None
        away_score = None
    return {
        "espn_id": str(raw["id"]),
        "league": league,
        "date": raw.get("date"),
        "home_id": str(home["team"]["id"]),
        "home_name": home["team"].get("displayName") or home["team"].get("name"),
        "home_score": home_score,
        "away_id": str(away["team"]["id"]),
        "away_name": away["team"].get("displayName") or away["team"].get("name"),
        "away_score": away_score,
        "state": state,
        "round": (raw.get("seasonType") or {}).get("name"),
    }


def parse_athlete(raw):
    position = raw.get("position") or {}
    team_ref = (raw.get("team") or {}).get("$ref", "")
    team_id = None
    if team_ref:
        last = team_ref.split("?")[0].rstrip("/").split("/")[-1]
        team_id = last if last.isdigit() else None
    return {
        "espn_id": str(raw["id"]),
        "name": raw.get("fullName") or raw.get("displayName"),
        "position": position.get("abbreviation"),
        "position_name": position.get("name"),
        "team_id": str(team_id) if team_id and team_id.isdigit() else None,
        "jersey": raw.get("jersey"),
        "age": raw.get("age"),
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
    splits = raw.get("splits") or {}
    for category in splits.get("categories", []):
        for stat in category.get("stats", []):
            key = wanted.get(stat["name"])
            if key is not None:
                out[key] = stat.get("value")
    return out


def parse_athlete_ids(page):
    """Athlete ids from a paginated athletes list (items are $refs)."""
    ids = []
    for item in page.get("items", []):
        ref = item.get("$ref", "")
        last = ref.split("?")[0].rstrip("/").split("/")[-1]
        if last.isdigit():
            ids.append(last)
    return ids


def parse_roster_starts(summary):
    """Who started and who was on the bench, from a match summary's
    rosters. Each roster entry carries a `starter` flag per athlete.
    Returns a list of dicts with athlete_id, team_id and starter."""
    starts = []
    for roster in summary.get("rosters", []) or []:
        team = roster.get("team") or {}
        team_id = str(team.get("id")) if team.get("id") else None
        for entry in roster.get("roster", []) or []:
            athlete = entry.get("athlete") or {}
            if athlete.get("id"):
                starts.append(
                    {
                        "athlete_id": str(athlete["id"]),
                        "team_id": team_id,
                        "starter": bool(entry.get("starter")),
                    }
                )
    return starts


def parse_injuries(raw):
    """Normalise an ESPN injuries payload (league or team level) into
    a list of dicts. ESPN's injury lists are often empty even when
    players are known to be out — callers must treat an empty list as
    "no data", not "everyone is fit"."""
    injuries = []
    for item in raw.get("injuries", []) or []:
        athlete = item.get("athlete") or {}
        if not athlete.get("id"):
            continue
        injuries.append(
            {
                "athlete_id": str(athlete["id"]),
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
    goals list only the scorer. Returns a list of dicts with
    athlete_id, name and event type ('goal', 'assist', 'yellow', 'red').
    """
    events = []
    for event in summary.get("keyEvents", []):
        etype = (event.get("type") or {}).get("type", "")
        participants = event.get("participants", [])
        if event.get("scoringPlay"):
            # Goal events list the scorer first and the assister second;
            # penalty goals list only the scorer.
            if not participants:
                continue
            scorer = participants[0].get("athlete") or {}
            if scorer.get("id"):
                events.append(
                    {
                        "athlete_id": str(scorer["id"]),
                        "name": scorer.get("displayName"),
                        "event_type": "goal",
                    }
                )
            if len(participants) > 1:
                assister = participants[1].get("athlete") or {}
                if assister.get("id"):
                    events.append(
                        {
                            "athlete_id": str(assister["id"]),
                            "name": assister.get("displayName"),
                            "event_type": "assist",
                        }
                    )
        elif etype == "yellow-card":
            if participants:
                athlete = participants[0].get("athlete") or {}
                if athlete.get("id"):
                    events.append(
                        {
                            "athlete_id": str(athlete["id"]),
                            "name": athlete.get("displayName"),
                            "event_type": "yellow",
                        }
                    )
        elif etype in ("red-card", "second-yellow"):
            if participants:
                athlete = participants[0].get("athlete") or {}
                if athlete.get("id"):
                    events.append(
                        {
                            "athlete_id": str(athlete["id"]),
                            "name": athlete.get("displayName"),
                            "event_type": "red",
                        }
                    )
    return events


class EspnClient:
    """Thin HTTP wrapper around ESPN's public soccer API."""

    def __init__(self, session=None, retries=2, timeout=20):
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.retries = retries
        self.timeout = timeout

    def _get(self, url):
        last_error = None
        for attempt in range(self.retries + 1):
            try:
                response = self.session.get(url, timeout=self.timeout)
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                time.sleep(1 + attempt)
        raise RuntimeError(f"ESPN request failed after {self.retries + 1} tries: {url}") from last_error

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
