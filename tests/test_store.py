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
        """
    )
    conn.execute(
        "INSERT INTO player_season_stats VALUES ('231388', '{\"goals\": 6}')"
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


if __name__ == "__main__":
    unittest.main()
