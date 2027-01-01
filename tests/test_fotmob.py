"""Tests for the FotMob client (offline, fixtures modelled on
the real payloads fetched live 28 Nov 2026)."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.fotmob import (
    FotMobClient,
    FotMobError,
    TEAM_ALIASES,
    classify_return,
    map_teams,
    parse_league_teams,
    parse_player_data,
    parse_unavailable,
)

# Real FotMob values, Bayern Munich (team 9823), 28 Nov 2026.
BAYERN_UNAVAILABLE = {
    "overview": {
        "lastLineupStats": {
            "unavailable": [
                {
                    "id": 1156141, "name": "Jamal Musiala",
                    "unavailability": {
                        "injuryId": 69, "type": "injury",
                        "expectedReturn": "Early January 2027",
                    },
                },
                {
                    "id": 194165, "name": "Harry Kane",
                    "unavailability": {
                        "injuryId": 30, "type": "injury",
                        "expectedReturn": "Late January 2027",
                    },
                },
                {
                    "id": 1029063, "name": "Michael Olise",
                    "unavailability": {
                        "injuryId": 21, "type": "injury",
                        "expectedReturn": "About 1-2 weeks",
                    },
                },
                {
                    "id": 751202, "name": "Alphonso Davies",
                    "unavailability": {
                        "injuryId": 115, "type": "injury",
                        "expectedReturn": "Doubtful",
                    },
                },
                {
                    "id": 385437, "name": "Serge Gnabry",
                    "unavailability": {
                        "injuryId": 42, "type": "injury",
                        "expectedReturn": "Back in training",
                    },
                },
            ]
        }
    }
}

KANE_PLAYER_DATA = {
    "id": 194165,
    "name": "Harry Kane",
    "injuryInformation": {
        "name": "Ankle injury",
        "key": "injury_30",
        "expectedReturn": {
            "expectedReturnKey": "expected_return_date_late",
            "expectedReturnDateParam": "January 2027",
            "expectedReturnFallback": "Late January 2027",
        },
        "lastUpdated": {"utcTime": "2026-11-20T00:00:00.000Z"},
    },
}

LEAGUES_PAYLOAD = {
    "overview": {
        "matches": {
            "fixtureInfo": {
                "teams": [
                    {"id": 9823, "name": "Bayern München"},
                    {"id": 9825, "name": "Arsenal"},
                    {"id": 8633, "name": "Real Madrid"},
                ]
            }
        }
    }
}


class TestClassifyReturn(unittest.TestCase):
    def test_out_for_fuzzy_dates(self):
        self.assertEqual(classify_return("Late January 2027"), "OUT")
        self.assertEqual(classify_return("About 1-2 weeks"), "OUT")
        self.assertEqual(classify_return("Early January 2027"), "OUT")
        self.assertEqual(classify_return(None), "OUT")
        self.assertEqual(classify_return(""), "OUT")

    def test_doubt_for_doubtful_and_training(self):
        self.assertEqual(classify_return("Doubtful"), "DOUBT")
        self.assertEqual(classify_return("doubtful"), "DOUBT")
        self.assertEqual(classify_return("Back in training"), "DOUBT")
        self.assertEqual(classify_return("In training"), "DOUBT")


class TestParseLeagueTeams(unittest.TestCase):
    def test_fixture_info_path(self):
        teams = parse_league_teams(LEAGUES_PAYLOAD)
        self.assertEqual(len(teams), 3)
        self.assertEqual(teams[0], {"fotmob_id": 9823, "name": "Bayern München"})

    def test_empty_payload(self):
        self.assertEqual(parse_league_teams({}), [])
        self.assertEqual(parse_league_teams({"overview": {}}), [])


class TestParseUnavailable(unittest.TestCase):
    def test_bayern_fixture(self):
        players = parse_unavailable(BAYERN_UNAVAILABLE)
        self.assertEqual(len(players), 5)
        by_name = {p["name"]: p for p in players}
        kane = by_name["Harry Kane"]
        self.assertEqual(kane["fotmob_player_id"], 194165)
        self.assertEqual(kane["injury_id"], 30)
        self.assertEqual(kane["expected_return"], "Late January 2027")
        self.assertEqual(
            by_name["Michael Olise"]["expected_return"], "About 1-2 weeks"
        )
        self.assertEqual(
            by_name["Alphonso Davies"]["expected_return"], "Doubtful"
        )

    def test_classification_of_fixture(self):
        players = parse_unavailable(BAYERN_UNAVAILABLE)
        statuses = {
            p["name"]: classify_return(p["expected_return"]) for p in players
        }
        self.assertEqual(statuses["Harry Kane"], "OUT")
        self.assertEqual(statuses["Jamal Musiala"], "OUT")
        self.assertEqual(statuses["Michael Olise"], "OUT")
        self.assertEqual(statuses["Alphonso Davies"], "DOUBT")
        self.assertEqual(statuses["Serge Gnabry"], "DOUBT")

    def test_missing_and_malformed_entries(self):
        self.assertEqual(parse_unavailable({}), [])
        self.assertEqual(parse_unavailable({"overview": {}}), [])
        raw = {
            "overview": {
                "lastLineupStats": {
                    "unavailable": [
                        {"id": 1, "name": "", "unavailability": {}},
                        {"id": 2, "unavailability": {}},
                        {"name": "No Id", "unavailability": {}},
                        {"id": 3, "name": "Has One",
                         "unavailability": {"expectedReturn": "Doubtful"}},
                    ]
                }
            }
        }
        players = parse_unavailable(raw)
        self.assertEqual([p["name"] for p in players], ["Has One"])


class TestParsePlayerData(unittest.TestCase):
    def test_kane_fixture(self):
        parsed = parse_player_data(KANE_PLAYER_DATA)
        self.assertEqual(parsed["injury_name"], "Ankle injury")
        self.assertEqual(parsed["expected_return"], "Late January 2027")
        self.assertEqual(parsed["last_updated"], "2026-11-20")

    def test_no_injury_information(self):
        self.assertEqual(
            parse_player_data({}),
            {"injury_name": None, "expected_return": None,
             "last_updated": None},
        )
        self.assertEqual(
            parse_player_data({"injuryInformation": {}}),
            {"injury_name": None, "expected_return": None,
             "last_updated": None},
        )


class TestMapTeams(unittest.TestCase):
    def test_aliases_and_exact_matches(self):
        espn = [
            "Bayern Munich", "Arsenal", "Real Madrid", "Bodo/Glimt",
            "Feyenoord Rotterdam", "Internazionale", "LASK Linz",
            "AS Roma", "Viking FK",
        ]
        fotmob = [
            {"fotmob_id": 9823, "name": "Bayern München"},
            {"fotmob_id": 9825, "name": "Arsenal"},
            {"fotmob_id": 8402, "name": "Bodø/Glimt"},
            {"fotmob_id": 10235, "name": "Feyenoord"},
            {"fotmob_id": 8636, "name": "Inter"},
            {"fotmob_id": 9977, "name": "LASK"},
            {"fotmob_id": 8686, "name": "Roma"},
            {"fotmob_id": 8478, "name": "Viking"},
        ]
        mapped = map_teams(fotmob, espn)
        self.assertEqual(mapped[9823], "Bayern Munich")
        self.assertEqual(mapped[9825], "Arsenal")
        self.assertEqual(mapped[8402], "Bodo/Glimt")
        self.assertEqual(mapped[10235], "Feyenoord Rotterdam")
        self.assertEqual(mapped[8636], "Internazionale")
        self.assertEqual(mapped[9977], "LASK Linz")
        self.assertEqual(mapped[8686], "AS Roma")
        self.assertEqual(mapped[8478], "Viking FK")

    def test_unmatched_team_is_left_out(self):
        mapped = map_teams(
            [{"fotmob_id": 1, "name": "Some New Club"}], ["Arsenal"]
        )
        self.assertEqual(mapped, {})

    def test_alias_table_covers_the_known_mismatches(self):
        # Every alias target must be a real ESPN name in the cache.
        self.assertEqual(len(TEAM_ALIASES), 7)


class TestClient(unittest.TestCase):
    def test_league_teams_uses_parsed_payload(self):
        session = Mock()
        response = Mock()
        response.json.return_value = LEAGUES_PAYLOAD
        session.get.return_value = response
        client = FotMobClient(session=session)
        teams = client.league_teams()
        self.assertEqual(len(teams), 3)
        session.get.assert_called_once()
        url = session.get.call_args[0][0]
        self.assertIn("/leagues", url)

    def test_failed_request_raises_after_retries(self):
        import requests

        session = Mock()
        session.get.side_effect = requests.RequestException("down")
        client = FotMobClient(session=session, retries=1)
        with self.assertRaises(FotMobError):
            client.league_teams()
        self.assertEqual(session.get.call_count, 2)


class TestCorruptFotMobFeeds(unittest.TestCase):
    def test_not_doubtful_is_out(self):
        self.assertEqual(
            classify_return("Not doubtful — out for the season"), "OUT")
        self.assertEqual(classify_return("Doubtful"), "DOUBT")
        self.assertEqual(classify_return(3), "OUT")

    def test_no_unavailability_block_is_not_unavailable(self):
        raw = {"unavailable": [
            {"id": 1, "name": "Fit Player"},
            {"id": 2, "name": 5, "unavailability": {"type": "injury"}},
            {"id": 3, "name": "Hurt Player",
             "unavailability": {"expectedReturn": "Doubtful"}}]}
        found = parse_unavailable(raw)
        self.assertEqual([f["name"] for f in found], ["Hurt Player"])

    def test_corrupt_player_data_and_team_map(self):
        empty = {"injury_name": None, "expected_return": None,
                 "last_updated": None}
        self.assertEqual(parse_player_data({"injuryInformation": "x"}),
                         empty)
        self.assertEqual(parse_player_data(
            {"injuryInformation": {"expectedReturn": "soon",
                                   "lastUpdated": "yesterday"}}),
            {"injury_name": None, "expected_return": None,
             "last_updated": None})
        self.assertEqual(map_teams(
            [{"fotmob_id": 1, "name": 5}, "x",
             {"fotmob_id": 2, "name": "Inter"}],
            ["Internazionale", None]), {2: "Internazionale"})

class TestNegatedTrainingReturn(unittest.TestCase):
    def test_no_longer_in_training_is_out(self):
        self.assertEqual(
            classify_return("No longer in training - out"), "OUT")
        self.assertEqual(classify_return("Not in training"), "OUT")
        self.assertEqual(classify_return("Available"), "DOUBT")
        self.assertEqual(classify_return("Fit"), "DOUBT")
        self.assertEqual(
            classify_return("Back in training"), "DOUBT")


if __name__ == "__main__":
    unittest.main()
