"""Tests for the store: per-league player stats, the migration of
old single-league caches, starter records and injuries."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.store import Store


def _make_old_db(path):
    """Build a cache in the pre-upgrade shape: player_season_stats
    keyed by player only (UCL stats)."""
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE teams (espn_id TEXT NOT NULL, league TEXT NOT NULL,
            name TEXT NOT NULL, abbreviation TEXT,
            PRIMARY KEY (espn_id, league));
        CREATE TABLE standings (league TEXT NOT NULL, espn_id TEXT NOT NULL,
            rank INTEGER, played INTEGER, wins INTEGER, draws INTEGER,
            losses INTEGER, goals_for INTEGER, goals_against INTEGER,
            goal_difference INTEGER, points INTEGER,
            PRIMARY KEY (league, espn_id));
        CREATE TABLE matches (espn_id TEXT PRIMARY KEY, league TEXT NOT NULL,
            date TEXT, home_id TEXT NOT NULL, home_name TEXT NOT NULL,
            home_score INTEGER, away_id TEXT NOT NULL, away_name TEXT NOT NULL,
            away_score INTEGER, state TEXT, round TEXT);
        CREATE TABLE players (espn_id TEXT PRIMARY KEY, name TEXT NOT NULL,
            position TEXT, position_name TEXT, team_id TEXT, jersey INTEGER,
            age INTEGER);
        CREATE TABLE player_season_stats (
            espn_id TEXT PRIMARY KEY, stats TEXT NOT NULL);
        CREATE TABLE player_match_events (espn_id TEXT NOT NULL,
            match_id TEXT NOT NULL, date TEXT, event_type TEXT NOT NULL,
            PRIMARY KEY (espn_id, match_id, event_type));
        CREATE TABLE injuries (espn_id TEXT NOT NULL,
            league TEXT NOT NULL, status TEXT, detail TEXT, updated TEXT,
            PRIMARY KEY (espn_id, league));
        """
    )
    conn.execute(
        "INSERT INTO player_season_stats VALUES ('231388', '{\"goals\": 6}')"
    )
    conn.execute(
        "INSERT INTO injuries VALUES "
        "('231388', 'uefa.champions', 'Out', 'Hamstring', '2026-11-28T20:00:00Z')"
    )
    conn.commit()
    conn.close()


class TestStoreMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        _make_old_db(self.tmp.name)
        self.store = Store(self.tmp.name)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_old_ucl_stats_kept_as_ucl_league(self):
        stats = self.store.player_stats("231388")
        self.assertEqual(stats, {"goals": 6})
        self.assertEqual(
            self.store.all_comp_stats("231388"),
            {"uefa.champions": {"goals": 6}},
        )

    def test_per_league_stats_coexist(self):
        self.store.upsert_player_stats("231388", {"goals": 9}, league="eng.1")
        self.store.upsert_player_stats("231388", {"goals": 1}, league="eng.fa")
        all_stats = self.store.all_comp_stats("231388")
        self.assertEqual(all_stats["uefa.champions"], {"goals": 6})
        self.assertEqual(all_stats["eng.1"], {"goals": 9})
        self.assertEqual(all_stats["eng.fa"], {"goals": 1})
        self.assertEqual(
            self.store.player_stats("231388", league="eng.1"), {"goals": 9}
        )
        self.assertIsNone(self.store.player_stats("231388", league="esp.1"))

    def test_starts_recorded_newest_first(self):
        self.store.record_player_start("231388", "m1", "2026-11-04T20:00Z", True)
        self.store.record_player_start("231388", "m2", "2026-11-24T20:00Z", False)
        self.store.record_player_start("231388", "m3", "2026-10-21T20:00Z", True)
        self.store.commit()
        starts = self.store.player_starts("231388")
        self.assertEqual(
            [(s["match_id"], s["starter"]) for s in starts],
            [("m2", 0), ("m1", 1), ("m3", 1)],
        )
        self.assertEqual(len(self.store.player_starts("231388", limit=2)), 2)

    def test_injuries_round_trip(self):
        self.store.upsert_injuries(
            [
                {
                    "athlete_id": "231388",
                    "status": "Out",
                    "detail": "Hamstring",
                }
            ],
            "uefa.champions",
            updated="2026-11-28T20:00:00Z",
        )
        injuries = self.store.injuries_for_player("231388")
        self.assertEqual(len(injuries), 1)
        self.assertEqual(injuries[0]["status"], "Out")
        self.assertEqual(injuries[0]["detail"], "Hamstring")
        # Re-upserting a league clears its old rows.
        self.store.upsert_injuries([], "uefa.champions")
        self.assertEqual(self.store.injuries_for_player("231388"), [])

    def test_old_injuries_table_migrates_with_source(self):
        # The old cache already had one ESPN injury row for Mbappé.
        injuries = self.store.injuries_for_player("231388")
        self.assertEqual(len(injuries), 1)
        self.assertEqual(injuries[0]["status"], "Out")
        self.assertEqual(injuries[0]["source"], "espn")


class TestMultiSourceInjuries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = Store(self.tmp.name)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_sources_coexist_and_api_football_wins(self):
        self.store.upsert_injuries(
            [{"athlete_id": "1", "status": "Out", "detail": "Hamstring"}],
            "uefa.champions",
            source="espn",
        )
        self.store.upsert_injuries(
            [{"athlete_id": "1", "status": "DOUBT", "detail": "Knock",
              "injury_type": "Knock", "return_date": "2026-12-04"}],
            "uefa.champions",
            source="fpl",
        )
        self.store.upsert_injuries(
            [{"athlete_id": "1", "status": "OUT", "detail": "Ankle injury",
              "injury_type": "Ankle injury", "return_date": "2027-02-20"}],
            "uefa.champions",
            source="api-football",
        )
        rows = self.store.injuries_for_player("1")
        self.assertEqual(
            [r["source"] for r in rows], ["api-football", "fpl", "espn"]
        )
        self.assertEqual(rows[0]["status"], "OUT")
        self.assertEqual(rows[0]["injury_type"], "Ankle injury")
        self.assertEqual(rows[0]["return_date"], "2027-02-20")

    def test_re_upsert_one_source_leaves_others(self):
        self.store.upsert_injuries(
            [{"athlete_id": "1", "status": "OUT", "detail": "Ankle"}],
            "uefa.champions",
            source="api-football",
        )
        self.store.upsert_injuries(
            [{"athlete_id": "1", "status": "Out", "detail": "Hamstring"}],
            "uefa.champions",
            source="espn",
        )
        # An empty ESPN refresh must not wipe the API-Football row.
        self.store.upsert_injuries([], "uefa.champions", source="espn")
        rows = self.store.injuries_for_player("1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "api-football")

    def test_fotmob_beats_fpl_for_non_pl_club(self):
        # A Bayern player has no FPL coverage, so FotMob wins
        # over FPL even though both list him.
        self.store.upsert_teams(
            [{"espn_id": "132", "name": "Bayern Munich",
              "abbreviation": "BAY"}],
            "uefa.champions",
        )
        self.store.upsert_players(
            [{"espn_id": "1", "name": "Harry Kane", "position": "F",
              "position_name": "Forward", "team_id": "132", "jersey": 9,
              "age": 33}]
        )
        self.store.upsert_injuries(
            [{"athlete_id": "1", "status": "DOUBT", "detail": "Knock"}],
            "uefa.champions",
            source="fpl",
        )
        self.store.upsert_injuries(
            [{"athlete_id": "1", "status": "OUT",
              "detail": "Ankle injury"}],
            "uefa.champions",
            source="fotmob",
        )
        rows = self.store.injuries_for_player("1")
        self.assertEqual(
            [r["source"] for r in rows], ["fotmob", "fpl"]
        )

    def test_fpl_beats_fotmob_for_pl_club(self):
        # An Arsenal player has FPL coverage, so FPL wins: it has
        # exact return dates and chance-of-playing percentages.
        self.store.upsert_teams(
            [{"espn_id": "359", "name": "Arsenal",
              "abbreviation": "ARS"}],
            "uefa.champions",
        )
        self.store.upsert_players(
            [{"espn_id": "1", "name": "Bukayo Saka", "position": "F",
              "position_name": "Forward", "team_id": "359", "jersey": 7,
              "age": 25}]
        )
        self.store.set_injury_coverage(
            "team:359", "fpl", "2026-11-28T21:00:00Z"
        )
        self.store.upsert_injuries(
            [{"athlete_id": "1", "status": "OUT",
              "detail": "Thigh injury"}],
            "uefa.champions",
            source="fotmob",
        )
        self.store.upsert_injuries(
            [{"athlete_id": "1", "status": "OUT", "detail": "Thigh injury",
              "injury_type": "Thigh injury",
              "return_date": "2026-12-20"}],
            "uefa.champions",
            source="fpl",
        )
        rows = self.store.injuries_for_player("1")
        self.assertEqual(
            [r["source"] for r in rows], ["fpl", "fotmob"]
        )
        self.assertEqual(rows[0]["return_date"], "2026-12-20")

    def test_api_football_first_regardless_of_club(self):
        self.store.upsert_teams(
            [{"espn_id": "359", "name": "Arsenal",
              "abbreviation": "ARS"}],
            "uefa.champions",
        )
        self.store.upsert_players(
            [{"espn_id": "1", "name": "Bukayo Saka", "position": "F",
              "position_name": "Forward", "team_id": "359", "jersey": 7,
              "age": 25}]
        )
        self.store.set_injury_coverage(
            "team:359", "fpl", "2026-11-28T21:00:00Z"
        )
        for source in ("espn", "fotmob", "fpl", "api-football"):
            self.store.upsert_injuries(
                [{"athlete_id": "1", "status": "OUT", "detail": "X"}],
                "uefa.champions",
                source=source,
            )
        rows = self.store.injuries_for_player("1")
        self.assertEqual(
            [r["source"] for r in rows],
            ["api-football", "fpl", "fotmob", "espn"],
        )

    def test_injury_coverage_round_trip(self):
        self.assertEqual(self.store.injury_coverage(), {})
        self.store.set_injury_coverage(
            "league:uefa.champions", "api-football", "2026-11-28T21:00:00Z"
        )
        self.store.set_injury_coverage(
            "team:359", "fpl", "2026-11-28T21:00:00Z"
        )
        coverage = self.store.injury_coverage()
        self.assertEqual(
            coverage["league:uefa.champions"]["source"], "api-football"
        )
        self.assertEqual(coverage["team:359"]["source"], "fpl")
        self.store.clear_injury_coverage(source="fpl")
        coverage = self.store.injury_coverage()
        self.assertIn("league:uefa.champions", coverage)
        self.assertNotIn("team:359", coverage)


class TestStoreGuards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "t.db")
        self.store.upsert_teams(
            [{"espn_id": "1", "name": "Arsenal"},
             {"espn_id": "2", "name": "Barcelona"}],
            "uefa.champions")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_search_wildcards_are_literal(self):
        self.assertEqual(self.store.find_team("%"), [])
        self.assertEqual(self.store.find_team("_"), [])
        self.assertEqual(self.store.find_team(""), [])
        self.assertEqual(self.store.find_team(None), [])
        self.assertEqual(len(self.store.find_team("ars")), 1)
        self.store.upsert_players(
            [{"espn_id": "9", "name": "Mbappé", "team_id": "1"}])
        self.assertEqual(self.store.find_player(""), [])
        self.assertEqual(self.store.find_player(123), [])
        self.assertEqual(len(self.store.find_player("mbappe")), 1)

    def test_finished_needs_both_scores_and_limits_clamp(self):
        self.store.upsert_matches([
            {"espn_id": "m1", "league": "uefa.champions",
             "date": "2026-09-16T20:00Z", "home_id": "1",
             "home_name": "A", "home_score": 2, "away_id": "2",
             "away_name": "B", "away_score": None, "state": "post"},
            {"espn_id": "m2", "league": "uefa.champions",
             "date": "2026-09-23T20:00Z", "home_id": "1",
             "home_name": "A", "home_score": None, "away_id": "2",
             "away_name": "B", "away_score": None, "state": "pre"},
        ])
        self.assertEqual(
            self.store.matches_for_team("1", finished_only=True), [])
        self.assertEqual(self.store.upcoming_fixtures(limit=0), [])
        self.assertEqual(self.store.upcoming_fixtures(limit=-1), [])
        self.store.record_player_start("9", "m1", "2026-09-16", True)
        self.store.commit()
        self.assertEqual(self.store.player_starts("9", limit=0), [])
        self.assertEqual(self.store.player_starts("9", limit=-1), [])
        self.assertEqual(len(self.store.player_starts("9")), 1)

    def test_corrupt_stats_and_unranked_standings(self):
        self.store.conn.execute(
            "INSERT INTO player_season_stats VALUES "
            "('9', 'uefa.champions', '{bad')")
        self.store.conn.commit()
        self.assertIsNone(self.store.player_stats("9"))
        self.assertEqual(self.store.all_comp_stats("9"), {})
        self.store.upsert_standings(
            [{"espn_id": "1", "rank": None},
             {"espn_id": "2", "rank": 1}], "uefa.champions")
        rows = self.store.standings("uefa.champions")
        self.assertEqual([r["espn_id"] for r in rows], ["2", "1"])


class TestSeasonStart(unittest.TestCase):
    def _store(self, matches):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / "t.db")
        self.addCleanup(store.close)
        store.upsert_matches(matches)
        return store

    def _match(self, mid, date, state):
        return {"espn_id": mid, "league": "uefa.champions",
                "date": date, "home_id": "1", "home_name": "A",
                "home_score": 1 if state == "post" else None,
                "away_id": "2", "away_name": "B",
                "away_score": 0 if state == "post" else None,
                "state": state}

    def test_future_july_fixture_does_not_move_the_season(self):
        store = self._store([
            self._match("m1", "2026-09-16T20:00Z", "post"),
            self._match("m2", "2027-05-29T20:00Z", "pre"),
            self._match("m3", "2027-07-15T20:00Z", "pre"),
        ])
        self.assertEqual(store.season_start(), "2026-07-01")

    def test_july_qualifier_belongs_to_its_own_season(self):
        store = self._store([
            self._match("m1", "2026-05-30T20:00Z", "post"),
            self._match("m2", "2026-07-14T20:00Z", "post"),
        ])
        self.assertEqual(store.season_start(), "2026-07-01")

    def test_corrupt_dates_do_not_move_the_season(self):
        store = self._store([
            self._match("m1", "2026-09-16T20:00Z", "post"),
            self._match("m2", "9999-13-01", "post"),
        ])
        self.assertEqual(store.season_start(), "2026-07-01")


class TestMatchEventOccurrences(unittest.TestCase):
    def test_hat_trick_rows_coexist_and_replay_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            for seq in (0, 1, 2, 0, 1, 2):
                store.record_player_event(
                    "9", "m1", "2026-09-16", "goal", seq=seq)
            store.commit()
            self.assertEqual(
                len(store.player_events("9", event_type="goal")), 3)
            store.close()


if __name__ == "__main__":
    unittest.main()


class TestStoreRound18(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(f"{self.tmp.name}/ucl.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_undated_fixture_sorts_last_and_starter_text(self):
        self.store.upsert_matches([
            {"espn_id": "u", "league": "uefa.champions", "date": None,
             "home_id": "1", "home_name": "A", "away_id": "2",
             "away_name": "B", "state": "pre"},
            {"espn_id": "d", "league": "uefa.champions",
             "date": "2027-01-19", "home_id": "1", "home_name": "A",
             "away_id": "2", "away_name": "B", "state": "pre"},
        ])
        self.store.commit()
        rows = self.store.upcoming_fixtures(limit=1)
        self.assertEqual([r["espn_id"] for r in rows], ["d"])
        self.store.record_player_start("1", "m", "2026-01-01", "false")
        self.store.commit()
        self.assertEqual(self.store.player_starts("1")[0]["starter"], 0)

    def test_impossible_date_does_not_move_season_start(self):
        self.store.upsert_matches([
            {"espn_id": "x", "league": "uefa.champions",
             "date": "2027-02-99", "home_id": "1", "home_name": "A",
             "away_id": "2", "away_name": "B", "state": "post",
             "home_score": 1, "away_score": 0},
        ])
        self.store.commit()
        self.assertIsNone(self.store.season_start())


class TestHugeLimits(unittest.TestCase):
    def test_huge_limit_and_count_cap_not_crash(self):
        # A huge int crashed float() in the limit/count
        # guards beside the huge gameweek already handled.
        from ucl.scout import fixture_difficulty
        from ucl.store import _safe_limit
        from ucl.xi import gameweek_clusters

        self.assertEqual(_safe_limit(10 ** 400), 1000000)
        self.assertEqual(_safe_limit(-(10 ** 400)), 0)
        self.assertEqual(_safe_limit(float("inf")), 0)

        class _Store:
            def standings(self, league):
                return []

            def matches_for_team(self, team_id, league=None):
                return []

            def matches(self, league=None):
                return []

            def upcoming_fixtures(self, league=None, limit=200):
                return []

        self.assertEqual(
            fixture_difficulty(_Store(), "1", count=10 ** 400),
            [])
        self.assertIsInstance(
            gameweek_clusters(_Store(), count=10 ** 400), list)


class TestCanonicalIdsAndState(unittest.TestCase):
    def test_id_spellings_and_state_casing_are_one_identity(self):
        # canonical_id reads 1, 1.0 and "01" as one club, and
        # models.Match reads "POST" as finished; the store's
        # raw-text SQL disagreed with both, so the same club
        # had no team, no finished matches and no stats
        # whenever a caller spelled the id the other way.
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db")
            store.upsert_teams(
                [{"espn_id": "01", "name": "Alpha",
                  "abbreviation": "ALP"}], "uefa.champions")
            store.upsert_standings(
                [{"espn_id": "1", "rank": 1, "played": 1,
                  "points": 3}], "uefa.champions")
            store.upsert_matches([
                {"espn_id": "10", "league": "uefa.champions",
                 "date": "2026-09-15", "home_id": "1",
                 "home_name": "Alpha", "home_score": 2,
                 "away_id": "2", "away_name": "Beta",
                 "away_score": 0, "state": "POST"},
                {"espn_id": "11", "league": "uefa.champions",
                 "date": "2026-09-22", "home_id": "01",
                 "home_name": "Alpha", "away_id": "3",
                 "away_name": "Gamma", "state": " PRE "},
            ])
            store.upsert_players(
                [{"espn_id": "7", "name": "P", "position": "M",
                  "team_id": "01"}])
            store.upsert_player_stats("7", {"goals": 1})
            self.assertEqual(
                [m["espn_id"] for m in store.matches_for_team("01")],
                ["10", "11"])
            self.assertEqual(
                [m["espn_id"] for m in store.matches_for_team(1.0)],
                ["10", "11"])
            self.assertEqual(
                [m["espn_id"] for m in store.matches_for_team(
                    "1", finished_only=True)], ["10"])
            self.assertEqual(
                [m["espn_id"] for m in store.upcoming_fixtures(
                    league="uefa.champions")], ["11"])
            self.assertEqual(store.get_team(1.0)["name"], "Alpha")
            self.assertEqual(
                store.leagues_for_team("01"), ["uefa.champions"])
            self.assertEqual(
                [r["name"] for r in store.standings(
                    "uefa.champions")], ["Alpha"])
            self.assertEqual(
                [p["name"] for p in store.players_for_team("1")],
                ["P"])
            self.assertEqual(store.player_stats("07"), {"goals": 1})
            self.assertEqual(store.player_stats(7.0), {"goals": 1})
            self.assertEqual(store.get_player("07")["name"], "P")
            self.assertEqual(store.get_match("010")["espn_id"], "10")
            store.set_injury_coverage("team:01", "fpl", "2026-09-15")
            self.assertIn("team:1", store.injury_coverage())
            store.close()
