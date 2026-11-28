"""Tests for the CLI report builders (offline, in-memory cache)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.cli import (
    format_fixtures,
    format_player_report,
    format_team_report,
    resolve_team,
)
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

    def test_team_report_shows_domestic_form(self):
        self.store.upsert_teams(
            [{"espn_id": "86", "name": "Real Madrid", "abbreviation": "RMA"}],
            "esp.1",
        )
        self.store.upsert_standings(
            [
                {
                    "espn_id": "86",
                    "rank": 2,
                    "played": 14,
                    "wins": 10,
                    "draws": 2,
                    "losses": 2,
                    "goals_for": 30,
                    "goals_against": 12,
                    "goal_difference": 18,
                    "points": 32,
                }
            ],
            "esp.1",
        )
        self.store.upsert_matches(
            [
                {
                    "espn_id": "d1",
                    "league": "esp.1",
                    "date": "2026-11-22T20:00Z",
                    "home_id": "86",
                    "home_name": "Real Madrid",
                    "home_score": 3,
                    "away_id": "90",
                    "away_name": "Sevilla",
                    "away_score": 0,
                    "state": "post",
                    "round": "Regular Season",
                }
            ]
        )
        report = format_team_report(self.store, "Real Madrid")
        self.assertIn("La Liga: #2 — 32 pts (10W 2D 2L), form W", report)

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


class TestPlayerReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)
        self.store.upsert_players(
            [
                {
                    "espn_id": "231388",
                    "name": "Kylian Mbappé",
                    "position": "F",
                    "position_name": "Forward",
                    "team_id": "86",
                    "jersey": 9,
                    "age": 27,
                }
            ]
        )
        self.store.upsert_player_stats(
            "231388",
            {
                "goals": 5,
                "assists": 2,
                "shots": 18,
                "shots_on_target": 11,
                "appearances": 5,
                "minutes": 450,
                "starts": 5,
                "yellow_cards": 1,
                "red_cards": 0,
                "recoveries": 3,
                "big_chances_created": 4,
            },
        )
        self.store.record_player_event("231388", "1", "2026-11-24T20:00Z", "goal")
        self.store.record_player_event("231388", "2", "2026-11-04T20:00Z", "assist")
        self.store.commit()

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_player_report_contents(self):
        report = format_player_report(self.store, "Mbappé")
        self.assertIn("Kylian Mbappé — Forward · Real Madrid", report)
        self.assertIn("5 apps (5 starts), 450 mins", report)
        self.assertIn("5 goals, 2 assists", report)
        self.assertIn("Per 90: 1.00 goals, 0.40 assists", report)
        self.assertIn("goal vs PSV Eindhoven", report)
        self.assertIn("assist vs AEK Athens", report)

    def test_player_not_found(self):
        from ucl.cli import resolve_player

        with self.assertRaises(LookupError):
            resolve_player(self.store, "Zanzibar")


class TestHeadToHead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_h2h_report(self):
        from ucl.cli import format_h2h

        report = format_h2h(self.store, "Real Madrid", "PSV")
        self.assertIn("Real Madrid vs PSV Eindhoven — head to head", report)
        self.assertIn("1 meetings: Real Madrid 1W, 0D, PSV Eindhoven 0W (goals 5-1)", report)
        self.assertIn("Real Madrid 5-1 PSV Eindhoven", report)

    def test_h2h_no_meetings(self):
        from ucl.cli import format_h2h

        report = format_h2h(self.store, "Real Madrid", "Real Madrid")
        self.assertIn("No past meetings", report)


class TestProjectFormat(unittest.TestCase):
    """format_project / format_watch doubt markers (project seed)."""

    def setUp(self):
        from test_project import _seed as project_seed

        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        project_seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_doubt_marker_in_project_and_watch(self):
        from ucl.cli import format_project, format_watch

        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "DOUBT",
              "detail": "Foot injury", "injury_type": "Foot injury"}],
            "uefa.champions",
            source="api-football",
        )
        self.assertIn("[DOUBT]", format_project(self.store, limit=10))
        self.assertIn("[DOUBT]", format_watch(self.store, limit=10))

    def test_no_marker_without_injury(self):
        from ucl.cli import format_project, format_watch

        self.assertNotIn("[DOUBT]", format_project(self.store, limit=10))
        self.assertNotIn("[DOUBT]", format_watch(self.store, limit=10))


if __name__ == "__main__":
    unittest.main()
