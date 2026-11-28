"""Tests for the CLI report builders (offline, in-memory cache)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.cli import format_fixtures, format_team_report, resolve_team
from ucl.store import Store


def _seed(store):
    store.upsert_teams(
        [
            {"espn_id": "86", "name": "Real Madrid", "abbreviation": "RMA"},
            {"espn_id": "148", "name": "PSV Eindhoven", "abbreviation": "PSV"},
        ],
        "uefa.champions",
    )
    store.upsert_standings(
        [
            {
                "espn_id": "86",
                "rank": 1,
                "played": 5,
                "wins": 5,
                "draws": 0,
                "losses": 0,
                "goals_for": 18,
                "goals_against": 8,
                "goal_difference": 10,
                "points": 15,
            }
        ],
        "uefa.champions",
    )
    store.upsert_matches(
        [
            {
                "espn_id": "1",
                "league": "uefa.champions",
                "date": "2026-11-24T20:00Z",
                "home_id": "86",
                "home_name": "Real Madrid",
                "home_score": 5,
                "away_id": "148",
                "away_name": "PSV Eindhoven",
                "away_score": 1,
                "state": "post",
                "round": "League Phase",
            },
            {
                "espn_id": "2",
                "league": "uefa.champions",
                "date": "2026-11-04T20:00Z",
                "home_id": "887",
                "home_name": "AEK Athens",
                "home_score": 2,
                "away_id": "86",
                "away_name": "Real Madrid",
                "away_score": 3,
                "state": "post",
                "round": "League Phase",
            },
            {
                "espn_id": "3",
                "league": "uefa.champions",
                "date": "2027-01-27T20:00Z",
                "home_id": "86",
                "home_name": "Real Madrid",
                "home_score": None,
                "away_id": "110",
                "away_name": "Internazionale",
                "away_score": None,
                "state": "pre",
                "round": "League Phase",
            },
        ]
    )


class TestTeamReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_resolve_team_by_name_and_abbreviation(self):
        self.assertEqual(resolve_team(self.store, "Real Madrid")["espn_id"], "86")
        self.assertEqual(resolve_team(self.store, "rma")["espn_id"], "86")
        self.assertEqual(resolve_team(self.store, "PSV")["espn_id"], "148")

    def test_resolve_team_not_found(self):
        with self.assertRaises(LookupError):
            resolve_team(self.store, "Zanzibar")

    def test_team_report_contents(self):
        report = format_team_report(self.store, "Real Madrid")
        self.assertIn("Real Madrid (RMA)", report)
        self.assertIn("#1", report)
        self.assertIn("15 pts", report)
        self.assertIn("UCL form (last 5): WW", report)
        self.assertIn("Real Madrid 5-1 PSV Eindhoven", report)
        self.assertIn("Internazionale", report)  # upcoming fixture

    def test_fixtures_lists_upcoming_only(self):
        listing = format_fixtures(self.store)
        self.assertIn("Internazionale", listing)
        self.assertNotIn("PSV Eindhoven", listing)

    def test_fixtures_for_team(self):
        listing = format_fixtures(self.store, team="Real Madrid")
        self.assertIn("Upcoming fixtures — Real Madrid", listing)
        self.assertIn("Internazionale", listing)

    def test_fixtures_for_team_with_none(self):
        listing = format_fixtures(self.store, team="PSV")
        self.assertIn("(none scheduled)", listing)


if __name__ == "__main__":
    unittest.main()
