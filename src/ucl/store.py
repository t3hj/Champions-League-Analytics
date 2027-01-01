"""Local SQLite cache.

All data fetched from ESPN lives here (data/ucl.db, gitignored), so the
CLI works offline after a refresh and stays well inside ESPN's fair use.
Refreshes overwrite the cached rows for the season.
"""

import json
import sqlite3
from pathlib import Path

from .models import canonical_id

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = REPO_ROOT / "data" / "ucl.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS teams (
    espn_id TEXT NOT NULL,
    league TEXT NOT NULL,
    name TEXT NOT NULL,
    abbreviation TEXT,
    PRIMARY KEY (espn_id, league)
);
CREATE TABLE IF NOT EXISTS standings (
    league TEXT NOT NULL,
    espn_id TEXT NOT NULL,
    rank INTEGER,
    played INTEGER,
    wins INTEGER,
    draws INTEGER,
    losses INTEGER,
    goals_for INTEGER,
    goals_against INTEGER,
    goal_difference INTEGER,
    points INTEGER,
    PRIMARY KEY (league, espn_id)
);
CREATE TABLE IF NOT EXISTS matches (
    espn_id TEXT PRIMARY KEY,
    league TEXT NOT NULL,
    date TEXT,
    home_id TEXT NOT NULL,
    home_name TEXT NOT NULL,
    home_score INTEGER,
    away_id TEXT NOT NULL,
    away_name TEXT NOT NULL,
    away_score INTEGER,
    state TEXT,
    round TEXT
);
CREATE TABLE IF NOT EXISTS players (
    espn_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    position TEXT,
    position_name TEXT,
    team_id TEXT,
    jersey INTEGER,
    age INTEGER
);
CREATE TABLE IF NOT EXISTS player_season_stats (
    espn_id TEXT NOT NULL,
    league TEXT NOT NULL DEFAULT 'uefa.champions',
    stats TEXT NOT NULL,
    PRIMARY KEY (espn_id, league)
);
CREATE TABLE IF NOT EXISTS player_match_events (
    espn_id TEXT NOT NULL,
    match_id TEXT NOT NULL,
    date TEXT,
    event_type TEXT NOT NULL,
    seq INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (espn_id, match_id, event_type, seq)
);
CREATE TABLE IF NOT EXISTS player_match_starts (
    espn_id TEXT NOT NULL,
    match_id TEXT NOT NULL,
    date TEXT,
    starter INTEGER NOT NULL,
    PRIMARY KEY (espn_id, match_id)
);
CREATE TABLE IF NOT EXISTS injuries (
    espn_id TEXT NOT NULL,
    league TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'espn',
    status TEXT,
    detail TEXT,
    injury_type TEXT,
    return_date TEXT,
    updated TEXT,
    PRIMARY KEY (espn_id, league, source)
);
CREATE TABLE IF NOT EXISTS injury_coverage (
    scope TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    updated TEXT
);
"""


def _safe_limit(limit, default=None):
    """A row limit: None means no limit only where the caller
    allows it; zero means no rows; a negative or corrupt limit
    is no rows, never SQLite's LIMIT -1 (unlimited)."""
    if limit is None:
        return default
    # Fractional/boolean/string limits truncating into a row
    # count are corrupt input, not a limit.
    # Range before float(): a huge int limit crashed
    # float() instead of capping, and bound into SQLite
    # it overflowed the int64 parameter besides.
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) \
            or not -1000000 <= limit <= 1000000 \
            or not float(limit).is_integer():
        return 1000000 if isinstance(limit, int) \
            and not isinstance(limit, bool) \
            and limit > 1000000 else 0
    return max(0, int(limit))


def _same_id(stored, wanted):
    """Stored id and caller id are one identity: canonical_id
    already reads 1, 1.0, "1", "01" and " 1 " as one club,
    but the SQL below compared raw text, so a caller spelling
    the id 1.0 or "01" found no team, no matches and no stats
    for a club plainly in the cache."""
    wanted_key = canonical_id(wanted)
    return wanted_key is not None and canonical_id(stored) == wanted_key


def _state_is(state, wanted):
    """Match state as the feed spelled it: "POST" and " post "
    are finished beside "post" (models.Match already reads
    them so), but the SQL compared exact text, so the same
    match was finished in form and upcoming in the cluster."""
    return isinstance(state, str) and state.strip().lower() == wanted


def _coverage_scope(scope):
    """A team coverage scope under its canonical id:
    "team:01" and "team:1" are one club's sweep, and keying
    coverage on the raw spelling hid a fresh FPL sweep from
    every lookup that spelled the club the other way."""
    if isinstance(scope, str) and scope.startswith("team:"):
        key = canonical_id(scope[len("team:"):])
        if key is not None:
            return f"team:{key}"
    return scope


class Store:
    def __init__(self, db_path=DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self._migrate()

    def _migrate(self):
        """Upgrade caches created before per-league player stats:
        the old player_season_stats table was keyed by player only
        (UCL stats). Rebuild it keyed by (player, league), keeping
        the old rows as the UCL league."""
        cols = [
            row[1]
            for row in self.conn.execute(
                "PRAGMA table_info(player_season_stats)"
            )
        ]
        if "league" not in cols:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS player_season_stats_new (
                    espn_id TEXT NOT NULL,
                    league TEXT NOT NULL DEFAULT 'uefa.champions',
                    stats TEXT NOT NULL,
                    PRIMARY KEY (espn_id, league)
                );
                INSERT OR IGNORE INTO player_season_stats_new
                    (espn_id, league, stats)
                    SELECT espn_id, 'uefa.champions', stats
                    FROM player_season_stats;
                DROP TABLE player_season_stats;
                ALTER TABLE player_season_stats_new
                    RENAME TO player_season_stats;
                """
            )
            self.conn.commit()
        # Injuries were keyed by (player, league) with no source:
        # rebuild keyed by (player, league, source) so ESPN,
        # API-Football and FPL rows for one player can coexist.
        # ESPN rows are kept as source 'espn'.
        injury_cols = [
            row[1]
            for row in self.conn.execute("PRAGMA table_info(injuries)")
        ]
        if "source" not in injury_cols:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS injuries_new (
                    espn_id TEXT NOT NULL,
                    league TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'espn',
                    status TEXT,
                    detail TEXT,
                    injury_type TEXT,
                    return_date TEXT,
                    updated TEXT,
                    PRIMARY KEY (espn_id, league, source)
                );
                INSERT OR IGNORE INTO injuries_new
                    (espn_id, league, source, status, detail, updated)
                    SELECT espn_id, league, 'espn', status, detail, updated
                    FROM injuries;
                DROP TABLE injuries;
                ALTER TABLE injuries_new RENAME TO injuries;
                """
            )
            self.conn.commit()

        # Match events were keyed by (player, match, type): a
        # hat-trick collapsed to one goal row. Rebuild keyed by
        # occurrence too, keeping old rows as the first occurrence.
        event_cols = [
            row[1]
            for row in self.conn.execute(
                "PRAGMA table_info(player_match_events)"
            )
        ]
        if event_cols and "seq" not in event_cols:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS player_match_events_new (
                    espn_id TEXT NOT NULL,
                    match_id TEXT NOT NULL,
                    date TEXT,
                    event_type TEXT NOT NULL,
                    seq INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (espn_id, match_id, event_type, seq)
                );
                INSERT OR IGNORE INTO player_match_events_new
                    (espn_id, match_id, date, event_type, seq)
                    SELECT espn_id, match_id, date, event_type, 0
                    FROM player_match_events;
                DROP TABLE player_match_events;
                ALTER TABLE player_match_events_new
                    RENAME TO player_match_events;
                """
            )
            self.conn.commit()

    def close(self):
        self.conn.close()

    # -- meta ---------------------------------------------------------
    def set_meta(self, key, value):
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.conn.commit()

    def get_meta(self, key):
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else None

    # -- teams and standings ------------------------------------------
    def upsert_teams(self, teams, league):
        self.conn.executemany(
            "INSERT INTO teams (espn_id, league, name, abbreviation) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(espn_id, league) DO UPDATE SET "
            "name = excluded.name, abbreviation = excluded.abbreviation",
            [(t["espn_id"], league, t["name"], t.get("abbreviation")) for t in teams],
        )
        self.conn.commit()

    def upsert_standings(self, entries, league):
        self.conn.executemany(
            "INSERT INTO standings "
            "(league, espn_id, rank, played, wins, draws, losses, "
            " goals_for, goals_against, goal_difference, points) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(league, espn_id) DO UPDATE SET "
            "rank = excluded.rank, played = excluded.played, "
            "wins = excluded.wins, draws = excluded.draws, "
            "losses = excluded.losses, goals_for = excluded.goals_for, "
            "goals_against = excluded.goals_against, "
            "goal_difference = excluded.goal_difference, "
            "points = excluded.points",
            [
                (
                    league,
                    e["espn_id"],
                    e.get("rank"),
                    e.get("played"),
                    e.get("wins"),
                    e.get("draws"),
                    e.get("losses"),
                    e.get("goals_for"),
                    e.get("goals_against"),
                    e.get("goal_difference"),
                    e.get("points"),
                )
                for e in entries
            ],
        )
        self.conn.commit()

    def standings(self, league):
        # Joined on canonical identity, not raw text: a team
        # row spelled "01" beside a standings row spelled "1"
        # dropped the club from the table entirely.
        teams = {}
        for row in self.conn.execute(
                "SELECT espn_id, name, abbreviation FROM teams "
                "WHERE league = ?", (league,)):
            teams.setdefault(canonical_id(row["espn_id"]), row)
        rows = self.conn.execute(
            "SELECT * FROM standings WHERE league = ? "
            "ORDER BY rank IS NULL, rank",
            (league,),
        ).fetchall()
        out = []
        for row in rows:
            team = teams.get(canonical_id(row["espn_id"]))
            if team is None:
                continue
            entry = dict(row)
            entry["name"] = team["name"]
            entry["abbreviation"] = team["abbreviation"]
            out.append(entry)
        return out

    def teams(self, league=None):
        if league:
            rows = self.conn.execute(
                "SELECT * FROM teams WHERE league = ? ORDER BY name", (league,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM teams ORDER BY name").fetchall()
        return [dict(row) for row in rows]

    def find_team(self, query):
        """Find a team by name or abbreviation (case-insensitive,
        partial match). A team can be listed under several leagues, so
        results are de-duplicated by team. Returns a list of matches."""
        if not isinstance(query, str) or not query.strip():
            return []
        escaped = (query.strip().lower()
                   .replace("\\", "\\\\").replace("%", "\\%")
                   .replace("_", "\\_"))
        pattern = f"%{escaped}%"
        rows = self.conn.execute(
            "SELECT espn_id, name, abbreviation, league "
            "FROM teams WHERE lower(name) LIKE ? ESCAPE '\\' "
            "OR lower(abbreviation) LIKE ? ESCAPE '\\' "
            "ORDER BY name, league",
            (pattern, pattern),
        ).fetchall()
        # One row per club: "01" in one league and "1" in
        # another listed the same club twice.
        seen = set()
        out = []
        for row in rows:
            key = canonical_id(row["espn_id"])
            if key in seen:
                continue
            seen.add(key)
            out.append(dict(row))
        return out

    def get_team(self, espn_id):
        for row in self.conn.execute("SELECT * FROM teams"):
            if _same_id(row["espn_id"], espn_id):
                return dict(row)
        return None

    def leagues_for_team(self, espn_id):
        leagues = []
        for row in self.conn.execute(
                "SELECT espn_id, league FROM teams"):
            if _same_id(row["espn_id"], espn_id) \
                    and row["league"] not in leagues:
                leagues.append(row["league"])
        return leagues

    # -- matches ------------------------------------------------------
    def upsert_matches(self, matches):
        self.conn.executemany(
            "INSERT INTO matches "
            "(espn_id, league, date, home_id, home_name, home_score, "
            " away_id, away_name, away_score, state, round) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(espn_id) DO UPDATE SET "
            "league = excluded.league, date = excluded.date, "
            "home_id = excluded.home_id, home_name = excluded.home_name, "
            "home_score = excluded.home_score, away_id = excluded.away_id, "
            "away_name = excluded.away_name, away_score = excluded.away_score, "
            "state = excluded.state, round = excluded.round",
            [
                (
                    m["espn_id"],
                    m["league"],
                    m.get("date"),
                    m["home_id"],
                    m["home_name"],
                    m.get("home_score"),
                    m["away_id"],
                    m["away_name"],
                    m.get("away_score"),
                    m.get("state"),
                    m.get("round"),
                )
                for m in matches
            ],
        )
        self.conn.commit()

    def season_start(self, league="uefa.champions"):
        """ISO date the current season started (1 July), derived
        from the latest finished match in the league. The cache
        holds prior seasons; current-season logic must not mix
        them in. A future fixture must not move the season: once
        next season's July qualifiers are cached, deriving from
        the latest match of any state put the start a year ahead
        and excluded the whole season just played. July matches
        belong to the season starting that July, so the start is
        1 July, not 1 August (which excluded July qualifiers
        from their own season)."""
        rows = self.conn.execute(
            "SELECT date, state FROM matches WHERE league = ?",
            (league,),
        ).fetchall()
        def valid(date):
            # A real calendar date: "2027-02-99" and "2027x07"
            # passed the year/month slice check and moved the
            # season start.
            if not isinstance(date, str) or len(date) < 10:
                return False
            from datetime import date as _date

            try:
                parsed = _date(int(date[:4]), int(date[5:7]),
                               int(date[8:10]))
            except ValueError:
                return False
            return (date[4] == "-" and date[7] == "-"
                    and 1900 < parsed.year < 2100)
        finished = [r["date"] for r in rows
                    if _state_is(r["state"], "post")
                    and valid(r["date"])]
        pool = finished or [r["date"] for r in rows if valid(r["date"])]
        if not pool:
            return None
        latest = max(pool)
        year, month = int(latest[:4]), int(latest[5:7])
        start_year = year if month >= 7 else year - 1
        return f"{start_year}-07-01"

    def matches_for_team(self, team_id, league=None, finished_only=False,
                         since=None):
        query = "SELECT * FROM matches WHERE 1 = 1 "
        params = []
        if league:
            query += "AND league = ? "
            params.append(league)
        if since:
            query += "AND date >= ? "
            params.append(since)
        query += "ORDER BY date"
        rows = []
        for row in self.conn.execute(query, params):
            if not (_same_id(row["home_id"], team_id)
                    or _same_id(row["away_id"], team_id)):
                continue
            if finished_only and not (
                    _state_is(row["state"], "post")
                    and row["home_score"] is not None
                    and row["away_score"] is not None):
                continue
            rows.append(dict(row))
        return rows

    def upcoming_fixtures(self, league=None, limit=20):
        # A "pre" fixture dated before the league's latest
        # finished match is stale, not upcoming: it headed the
        # gameweek clusters as a matchday already played past.
        query = (
            "SELECT * FROM matches WHERE "
            "(lower(trim(state)) = 'pre' OR state IS NULL) "
            "AND (date IS NULL OR date = '' OR substr(date, 1, 10) >= "
            "COALESCE((SELECT substr(MAX(m2.date), 1, 10) FROM matches m2 "
            "WHERE lower(trim(m2.state)) = 'post' "
            "AND (? IS NULL OR m2.league = ?)), "
            "'0000-00-00')) "
        )
        params = [league, league]
        if league:
            query += "AND league = ? "
            params.append(league)
        # Undated fixtures sort last: SQLite puts NULL dates
        # first, so an undated row headed the list (and ate the
        # limit) ahead of the dated fixture actually coming up —
        # every other surface already sorts them last.
        query += "ORDER BY date IS NULL, date = '', date LIMIT ?"
        params.append(_safe_limit(limit, default=20))
        rows = self.conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def get_match(self, espn_id):
        for row in self.conn.execute("SELECT * FROM matches"):
            if _same_id(row["espn_id"], espn_id):
                return dict(row)
        return None

    # -- players ------------------------------------------------------
    def upsert_players(self, players):
        self.conn.executemany(
            "INSERT INTO players "
            "(espn_id, name, position, position_name, team_id, jersey, age) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(espn_id) DO UPDATE SET "
            "name = excluded.name, position = excluded.position, "
            "position_name = excluded.position_name, "
            "team_id = excluded.team_id, jersey = excluded.jersey, "
            "age = excluded.age",
            [
                (
                    p["espn_id"],
                    p["name"],
                    p.get("position"),
                    p.get("position_name"),
                    p.get("team_id"),
                    p.get("jersey"),
                    p.get("age"),
                )
                for p in players
            ],
        )
        self.conn.commit()

    def upsert_player_stats(self, espn_id, stats, league="uefa.champions"):
        self.conn.execute(
            "INSERT INTO player_season_stats (espn_id, league, stats) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(espn_id, league) DO UPDATE SET stats = excluded.stats",
            (espn_id, league, json.dumps(stats)),
        )
        self.conn.commit()

    def find_player(self, query):
        """Find a player by name, ignoring case and accents (so
        'Mbappe' matches 'Mbappé'). Returns a list of matches."""
        import unicodedata

        def normalize(text):
            decomposed = unicodedata.normalize(
                "NFKD", text if isinstance(text, str) else "")
            return "".join(
                ch for ch in decomposed if not unicodedata.combining(ch)
            ).lower()

        if not isinstance(query, str) or not query.strip():
            return []
        needle = normalize(query.strip())
        if not needle:
            return []
        rows = self.conn.execute("SELECT * FROM players ORDER BY name").fetchall()
        return [
            dict(row) for row in rows if needle in normalize(row["name"])
        ]

    def player_stats(self, espn_id, league="uefa.champions"):
        row = None
        for candidate in self.conn.execute(
                "SELECT espn_id, stats FROM player_season_stats "
                "WHERE league = ?", (league,)):
            if _same_id(candidate["espn_id"], espn_id):
                row = candidate
                break
        if not row:
            return None
        try:
            stats = json.loads(row["stats"])
        except (TypeError, ValueError):
            return None
        return stats if isinstance(stats, dict) else None

    def all_comp_stats(self, espn_id):
        """Season stats for one player in every cached competition:
        {league: stats dict}."""
        rows = self.conn.execute(
            "SELECT espn_id, league, stats FROM player_season_stats"
        ).fetchall()
        out = {}
        for row in rows:
            if not _same_id(row["espn_id"], espn_id):
                continue
            try:
                stats = json.loads(row["stats"])
            except (TypeError, ValueError):
                continue
            if isinstance(stats, dict):
                out[row["league"]] = stats
        return out

    def record_player_start(self, espn_id, match_id, date, starter):
        # Parsed, not truthiness: the text "false" is truthy and
        # started every bench player whose flag arrived as a
        # string (the ESPN parser was fixed for this; the store
        # write was not).
        if isinstance(starter, str):
            starter = starter.strip().lower() in ("true", "1", "yes")
        self.conn.execute(
            "INSERT OR REPLACE INTO player_match_starts "
            "(espn_id, match_id, date, starter) VALUES (?, ?, ?, ?)",
            (str(espn_id), str(match_id), date, 1 if starter else 0),
        )

    def player_starts(self, espn_id, limit=None):
        """Most recent starter/bench records for a player, newest
        first. Each row: {match_id, date, starter}."""
        rows = [
            {"match_id": row["match_id"], "date": row["date"],
             "starter": row["starter"]}
            for row in self.conn.execute(
                "SELECT espn_id, match_id, date, starter "
                "FROM player_match_starts ORDER BY date DESC")
            if _same_id(row["espn_id"], espn_id)
        ]
        if limit is not None:
            rows = rows[:_safe_limit(limit)]
        return rows

    def upsert_injuries(self, injuries, league, source="espn", updated=None):
        """Replace one source's injury rows for a league. Sources
        are kept separate, so an ESPN refresh (whose lists are often
        empty) never wipes API-Football or FPL rows."""
        self.conn.execute(
            "DELETE FROM injuries WHERE league = ? AND source = ?",
            (league, source),
        )
        # A source listing one player twice crashed the whole
        # refresh on the primary key, after the delete above.
        deduped = {}
        for inj in injuries:
            if isinstance(inj, dict) and inj.get("athlete_id") is not None:
                # "07" beside 7 is one player listed twice;
                # raw-text dedupe kept both and the insert
                # then held two rows for one man.
                key = canonical_id(inj["athlete_id"])
                deduped[key if key is not None
                        else str(inj["athlete_id"])] = inj
        injuries = list(deduped.values())
        self.conn.executemany(
            "INSERT INTO injuries "
            "(espn_id, league, source, status, detail, injury_type, "
            " return_date, updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ",
            [
                (
                    inj["athlete_id"],
                    league,
                    source,
                    inj.get("status"),
                    inj.get("detail"),
                    inj.get("injury_type"),
                    inj.get("return_date"),
                    updated,
                )
                for inj in injuries
            ],
        )
        self.conn.commit()

    def injuries_for_player(self, espn_id):
        """Injury rows for a player, best source first:
        API-Football (UCL-wide — rows only exist when its date
        probe returned real data), then FPL for Premier League
        clubs (it has exact return dates and chance-of-playing
        percentages) or FotMob elsewhere, then the other source,
        then ESPN (whose lists are often empty)."""
        rows = [dict(row) for row in self.conn.execute(
            "SELECT * FROM injuries")
            if _same_id(row["espn_id"], espn_id)]
        coverage = self.injury_coverage()
        player = None
        for candidate in self.conn.execute(
                "SELECT espn_id, team_id FROM players"):
            if _same_id(candidate["espn_id"], espn_id):
                player = candidate
                break
        team_scope = _coverage_scope(
            f"team:{player['team_id']}" if player
            and player["team_id"] else "")
        fpl_covered = bool(
            player
            and player["team_id"]
            and coverage.get(team_scope, {}).get("source") == "fpl"
        )

        def _rank(row):
            source = row.get("source")
            if source == "api-football":
                return 0
            if source == "fpl":
                return 1 if fpl_covered else 2
            if source == "fotmob":
                return 2 if fpl_covered else 1
            return 3

        # A fresh FPL sweep for a Premier League club is complete:
        # absence from it means available, so a stale FotMob row
        # must not keep a fit PL player (e.g. Gakpo) ruled out.
        # Same for a fresh API-Football league sweep.
        from datetime import datetime, timezone
        def _fresh(scope):
            cov = coverage.get(scope) or {}
            try:
                age = datetime.now(timezone.utc) - datetime.fromisoformat(
                    str(cov.get("updated")).replace("Z", "+00:00"))
                # Future coverage is corrupt, not fresh: it hid
                # every other source's rows indefinitely.
                return -3600 <= age.total_seconds() < 3 * 86400
            except (TypeError, ValueError):
                return False
        if _fresh("league:uefa.champions") and coverage.get(
                "league:uefa.champions", {}).get("source") == "api-football":
            return [r for r in rows if r.get("source") == "api-football"]
        if fpl_covered and _fresh(team_scope):
            return [r for r in rows if r.get("source") == "fpl"]
        rows.sort(key=_rank)
        return rows

    # -- injury coverage --------------------------------------------
    # A scope is "league:<slug>" (API-Football covers a whole
    # league) or "team:<espn_id>" (FPL covers one club at a time).
    # Availability only says AVAILABLE when a player's league or
    # team has a coverage row — i.e. a real injury source reported
    # for them. ESPN fetches never set coverage: its empty lists
    # are known to be missing data, not proof of fitness.
    def set_injury_coverage(self, scope, source, updated):
        scope = _coverage_scope(scope)
        self.conn.execute(
            "INSERT INTO injury_coverage (scope, source, updated) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(scope) DO UPDATE SET "
            "source = excluded.source, updated = excluded.updated",
            (scope, source, updated),
        )
        self.conn.commit()

    def injury_coverage(self):
        rows = self.conn.execute(
            "SELECT * FROM injury_coverage"
        ).fetchall()
        return {
            _coverage_scope(row["scope"]): {
                "source": row["source"],
                "updated": row["updated"],
            }
            for row in rows
        }

    def clear_injury_coverage(self, source=None):
        if source:
            self.conn.execute(
                "DELETE FROM injury_coverage WHERE source = ?", (source,)
            )
        else:
            self.conn.execute("DELETE FROM injury_coverage")
        self.conn.commit()

    def get_player(self, espn_id):
        for row in self.conn.execute("SELECT * FROM players"):
            if _same_id(row["espn_id"], espn_id):
                return dict(row)
        return None

    def players_for_team(self, team_id):
        return [dict(row) for row in self.conn.execute(
            "SELECT * FROM players ORDER BY name")
            if _same_id(row["team_id"], team_id)]

    def record_player_event(self, espn_id, match_id, date, event_type,
                            seq=0):
        if isinstance(seq, bool) or not isinstance(seq, (int, float)) \
                or not float(seq).is_integer():
            seq = 0
        seq = max(0, int(seq))
        self.conn.execute(
            "INSERT OR IGNORE INTO player_match_events "
            "(espn_id, match_id, date, event_type, seq) "
            "VALUES (?, ?, ?, ?, ?)",
            (str(espn_id), str(match_id), date, event_type, seq),
        )

    def player_events(self, espn_id, event_type=None, since=None):
        query = "SELECT * FROM player_match_events WHERE 1 = 1 "
        params = []
        if event_type:
            query += "AND event_type = ? "
            params.append(event_type)
        if since:
            query += "AND date >= ? "
            params.append(since)
        query += "ORDER BY date"
        return [dict(row) for row in self.conn.execute(query, params)
                if _same_id(row["espn_id"], espn_id)]

    def commit(self):
        self.conn.commit()
