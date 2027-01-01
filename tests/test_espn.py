"""Unit tests for the ESPN parsers (offline, inline fixtures) and a live
smoke test (runs only with UCL_LIVE=1)."""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.espn import (
    CUP_LEAGUES,
    parse_athlete,
    parse_athlete_ids,
    parse_athlete_season_stats,
    parse_event,
    parse_injuries,
    parse_key_events,
    parse_roster_starts,
    parse_standings_entry,
    parse_team,
)
from ucl.form import form_string, head_to_head
from ucl.models import Match

STANDINGS_ENTRY = {
    "team": {"id": "86", "displayName": "Real Madrid", "abbreviation": "RMA"},
    "stats": [
        {"name": "gamesPlayed", "value": 5.0},
        {"name": "wins", "value": 5.0},
        {"name": "ties", "value": 0.0},
        {"name": "losses", "value": 0.0},
        {"name": "points", "value": 15.0},
        {"name": "pointsFor", "value": 18.0},
        {"name": "pointsAgainst", "value": 8.0},
        {"name": "pointDifferential", "value": 10.0},
        {"name": "rank", "value": 1.0},
    ],
}

SCOREBOARD_EVENT = {
    "id": "401915378",
    "date": "2026-11-25T20:00Z",
    "seasonType": {"name": "League Phase"},
    "competitions": [
        {
            "status": {"type": {"state": "post", "completed": True}},
            "competitors": [
                {
                    "homeAway": "home",
                    "score": "1",
                    "team": {"id": "21922", "displayName": "Sabah FK"},
                },
                {
                    "homeAway": "away",
                    "score": "4",
                    "team": {"id": "83", "displayName": "Barcelona"},
                },
            ],
        }
    ],
}

SCHEDULE_EVENT = {
    "id": "401915298",
    "date": "2026-11-24T20:00Z",
    "seasonType": {"name": "League Phase"},
    "competitions": [
        {
            "status": {"type": {"state": "post", "completed": True}},
            "competitors": [
                {
                    "homeAway": "home",
                    "winner": True,
                    "score": {"displayValue": "5", "value": 5.0},
                    "team": {"id": "86", "displayName": "Real Madrid"},
                },
                {
                    "homeAway": "away",
                    "winner": False,
                    "score": {"displayValue": "1", "value": 1.0},
                    "team": {"id": "148", "displayName": "PSV Eindhoven"},
                },
            ],
        }
    ],
}


class TestParsers(unittest.TestCase):
    def test_parse_standings_entry(self):
        row = parse_standings_entry(STANDINGS_ENTRY)
        self.assertEqual(row["name"], "Real Madrid")
        self.assertEqual(row["rank"], 1)
        self.assertEqual(row["points"], 15)
        self.assertEqual(row["wins"], 5)
        self.assertEqual(row["goal_difference"], 10)

    def test_parse_event_scoreboard_scores(self):
        match = parse_event(SCOREBOARD_EVENT, "uefa.champions")
        self.assertEqual(match["home_name"], "Sabah FK")
        self.assertEqual(match["home_score"], 1)
        self.assertEqual(match["away_score"], 4)
        self.assertEqual(match["state"], "post")

    def test_parse_event_schedule_score_objects(self):
        match = parse_event(SCHEDULE_EVENT, "uefa.champions")
        self.assertEqual(match["home_score"], 5)
        self.assertEqual(match["away_score"], 1)

    def test_parse_event_unplayed(self):
        event = dict(SCHEDULE_EVENT)
        event["competitions"] = [
            {
                "status": {"type": {"state": "pre", "completed": False}},
                "competitors": [
                    {
                        "homeAway": "home",
                        "team": {"id": "86", "displayName": "Real Madrid"},
                    },
                    {
                        "homeAway": "away",
                        "team": {"id": "148", "displayName": "PSV Eindhoven"},
                    },
                ],
            }
        ]
        match = parse_event(event, "uefa.champions")
        self.assertIsNone(match["home_score"])
        self.assertEqual(match["state"], "pre")

    def test_parse_team(self):
        team = parse_team(
            {"id": "86", "displayName": "Real Madrid", "abbreviation": "RMA"}
        )
        self.assertEqual(team, {"espn_id": "86", "name": "Real Madrid", "abbreviation": "RMA"})

    def test_parse_athlete(self):
        athlete = parse_athlete(
            {
                "id": "3368",
                "fullName": "André Silva",
                "position": {"abbreviation": "F", "name": "Forward"},
                "team": {"$ref": "http://x/seasons/2026/teams/437?lang=en"},
                "jersey": 19,
                "age": 31,
            }
        )
        self.assertEqual(athlete["name"], "André Silva")
        self.assertEqual(athlete["position"], "F")
        self.assertEqual(athlete["team_id"], "437")

    def test_parse_athlete_ids(self):
        page = {
            "count": 3,
            "items": [
                {"$ref": "http://x/athletes/3368?lang=en"},
                {"$ref": "http://x/athletes/231388?lang=en"},
                {"$ref": "http://x/athletes/291281?lang=en"},
            ],
        }
        self.assertEqual(parse_athlete_ids(page), ["3368", "231388", "291281"])

    def test_parse_roster_starts(self):
        summary = {
            "rosters": [
                {
                    "team": {"id": "86", "displayName": "Real Madrid"},
                    "roster": [
                        {
                            "starter": True,
                            "athlete": {"id": "134283", "displayName": "Thibaut Courtois"},
                        },
                        {
                            "starter": False,
                            "athlete": {"id": "999001", "displayName": "Bench Keeper"},
                        },
                    ],
                },
                {
                    "team": {"id": "148", "displayName": "PSV Eindhoven"},
                    "roster": [
                        {
                            "starter": True,
                            "athlete": {"id": "555", "displayName": "PSV Starter"},
                        },
                    ],
                },
            ]
        }
        starts = parse_roster_starts(summary)
        self.assertEqual(len(starts), 3)
        by_id = {s["athlete_id"]: s for s in starts}
        self.assertTrue(by_id["134283"]["starter"])
        self.assertFalse(by_id["999001"]["starter"])
        self.assertEqual(by_id["555"]["team_id"], "148")
        self.assertEqual(parse_roster_starts({}), [])

    def test_parse_injuries(self):
        raw = {
            "injuries": [
                {
                    "athlete": {"id": "123", "displayName": "Hurt Player"},
                    "status": "Out",
                    "details": "Hamstring",
                    "date": "2026-11-20T00:00Z",
                },
                {"athlete": {}, "status": "Out"},
            ]
        }
        injuries = parse_injuries(raw)
        self.assertEqual(len(injuries), 1)
        self.assertEqual(injuries[0]["athlete_id"], "123")
        self.assertEqual(injuries[0]["status"], "Out")
        self.assertEqual(injuries[0]["detail"], "Hamstring")
        self.assertEqual(parse_injuries({"injuries": []}), [])
        self.assertEqual(parse_injuries({}), [])

    def test_cup_leagues_covered(self):
        # The big-five domestic cups, verified live against ESPN.
        for slug in (
            "eng.fa",
            "eng.league_cup",
            "esp.copa_del_rey",
            "ger.dfb_pokal",
            "ita.coppa_italia",
            "fra.coupe_de_france",
            "ned.cup",
        ):
            self.assertIn(slug, CUP_LEAGUES)

    def test_parse_key_events(self):
        summary = {
            "keyEvents": [
                {
                    "scoringPlay": True,
                    "type": {"type": "goal", "text": "Goal"},
                    "participants": [
                        {"athlete": {"id": "235818", "displayName": "Federico Valverde"}},
                        {"athlete": {"id": "310452", "displayName": "Arda Güler"}},
                    ],
                },
                {
                    "scoringPlay": True,
                    "type": {"type": "penalty---scored", "text": "Penalty - Scored"},
                    "participants": [
                        {"athlete": {"id": "103485", "displayName": "Ivan Perisic"}},
                    ],
                },
                {
                    "scoringPlay": False,
                    "type": {"type": "yellow-card", "text": "Yellow Card"},
                    "participants": [
                        {"athlete": {"id": "265919", "displayName": "Aurélien Tchouaméni"}},
                    ],
                },
                {
                    "scoringPlay": False,
                    "type": {"type": "kickoff", "text": "Kickoff"},
                    "participants": [],
                },
            ]
        }
        events = parse_key_events(summary)
        self.assertEqual(
            [(e["athlete_id"], e["event_type"]) for e in events],
            [
                ("235818", "goal"),
                ("310452", "assist"),
                ("103485", "goal"),
                ("265919", "yellow"),
            ],
        )
        raw = {
            "splits": {
                "categories": [
                    {
                        "name": "offensive",
                        "stats": [
                            {"name": "totalGoals", "value": 2.0},
                            {"name": "goalAssists", "value": 1.0},
                            {"name": "totalShots", "value": 9.0},
                            {"name": "shotsOnTarget", "value": 5.0},
                        ],
                    },
                    {
                        "name": "general",
                        "stats": [
                            {"name": "appearances", "value": 5.0},
                            {"name": "minutes", "value": 220.0},
                            {"name": "yellowCards", "value": 1.0},
                        ],
                    },
                    {
                        "name": "goalKeeping",
                        "stats": [
                            {"name": "cleanSheet", "value": 0.0},
                            {"name": "saves", "value": 0.0},
                        ],
                    },
                ]
            }
        }
        stats = parse_athlete_season_stats(raw)
        self.assertEqual(stats["goals"], 2.0)
        self.assertEqual(stats["assists"], 1.0)
        self.assertEqual(stats["minutes"], 220.0)
        self.assertEqual(stats["shots_on_target"], 5.0)


def _match(home, away, hs, as_, date, state="post"):
    return {
        "espn_id": f"{home}-{away}-{date}",
        "league": "uefa.champions",
        "date": date,
        "home_id": home,
        "home_name": home,
        "home_score": hs,
        "away_id": away,
        "away_name": away,
        "away_score": as_,
        "state": state,
    }


class TestForm(unittest.TestCase):
    def test_form_string(self):
        matches = [
            _match("86", "148", 5, 1, "2026-11-24T20:00Z"),
            _match("887", "86", 2, 3, "2026-11-04T20:00Z"),
            _match("86", "11420", 4, 1, "2026-10-21T20:00Z"),
            _match("104", "86", 3, 4, "2026-10-14T20:00Z"),
            _match("86", "110", 2, 1, "2026-09-08T20:00Z"),
            _match("86", "148", None, None, "2027-01-27T20:00Z", state="pre"),
        ]
        self.assertEqual(form_string(matches, "86"), "WWWWW")

    def test_head_to_head(self):
        matches = [
            _match("86", "148", 5, 1, "2026-11-24T20:00Z"),
            _match("148", "86", 1, 1, "2025-10-01T20:00Z"),
            _match("86", "110", 2, 1, "2026-09-08T20:00Z"),
        ]
        meetings = head_to_head(matches, "86", "148")
        self.assertEqual(len(meetings), 2)
        self.assertEqual(meetings[0]["away_score"], 1)
        self.assertEqual(meetings[1]["home_score"], 5)

    def test_match_result_for(self):
        match = Match(**_match("86", "148", 5, 1, "2026-11-24T20:00Z"))
        self.assertEqual(match.result_for("86"), "W")
        self.assertEqual(match.result_for("148"), "L")
        drawn = Match(**_match("86", "148", 2, 2, "2026-11-24T20:00Z"))
        self.assertEqual(drawn.result_for("86"), "D")
        # A team that did not play gets no result, not the away
        # team's, and a half-scored post match is not finished.
        self.assertIsNone(match.result_for("999"))
        half = Match(**_match("86", "148", 5, None, "2026-11-24T20:00Z"))
        self.assertFalse(half.finished)
        self.assertIsNone(half.result_for("86"))


@unittest.skipUnless(os.environ.get("UCL_LIVE"), "live ESPN test (set UCL_LIVE=1)")
class TestLiveEspn(unittest.TestCase):
    def test_standings_has_36_teams(self):
        from ucl.espn import EspnClient

        client = EspnClient()
        raw = client.standings("uefa.champions")
        entries = raw["children"][0]["standings"]["entries"]
        self.assertEqual(len(entries), 36)

    def test_scoreboard_returns_events(self):
        from ucl.espn import EspnClient

        client = EspnClient()
        raw = client.scoreboard("uefa.champions")
        self.assertGreater(len(raw["events"]), 0)


class TestKeyEventOccurrences(unittest.TestCase):
    def test_hat_trick_is_three_goals_and_own_goal_is_none(self):
        goal = {"scoringPlay": True, "type": {"type": "goal"},
                "participants": [{"athlete": {"id": "9"}}]}
        events = parse_key_events({"keyEvents": [goal, goal, goal]})
        self.assertEqual([e["seq"] for e in events], [0, 1, 2])
        own = {"scoringPlay": True, "type": {"type": "own-goal"},
               "participants": [{"athlete": {"id": "1"}}]}
        self.assertEqual(parse_key_events({"keyEvents": [own]}), [])

    def test_corrupt_summary_is_no_events_not_a_crash(self):
        self.assertEqual(parse_key_events(None), [])
        self.assertEqual(parse_key_events({"keyEvents": "x"}), [])
        self.assertEqual(parse_key_events(
            {"keyEvents": [None, {"scoringPlay": True,
                                  "participants": [None]}]}), [])


class TestCorruptFeedValues(unittest.TestCase):
    def test_a_club_is_not_its_own_opponent(self):
        raw = {"id": "1", "competitions": [{"competitors": [
            {"homeAway": "home", "score": "1",
             "team": {"id": "5", "displayName": "A"}}],
            "status": {"type": {"state": "post"}}}]}
        with self.assertRaises(ValueError):
            parse_event(raw, "uefa.champions")

    def test_corrupt_scores_are_missing_not_truncated(self):
        # "1_0" was a 10-0 result and an Arabic-digit score
        # a win, spellings no feed writes.
        for score in (True, float("inf"), "2.9", "-3", "x",
                      "1_0", "٢", "2e0"):
            raw = {"id": "1", "competitions": [{"competitors": [
                {"homeAway": "home", "score": score, "team": {"id": "5"}},
                {"homeAway": "away", "score": "0", "team": {"id": "6"}}],
                "status": {"type": {"state": "POST"}}}]}
            match = parse_event(raw, "uefa.champions")
            self.assertIsNone(match["home_score"], score)
            self.assertEqual(match["away_score"], 0)

    def test_bench_flag_as_text_does_not_start_the_player(self):
        starts = parse_roster_starts({"rosters": [{"team": {"id": 1},
            "roster": [{"athlete": {"id": 9}, "starter": "false"},
                       {"athlete": {"id": 9}, "starter": True},
                       {"athlete": {"id": 10}, "starter": "true"}]}]})
        self.assertEqual(
            [(s["athlete_id"], s["starter"]) for s in starts],
            [("9", False), ("10", True)])

    def test_corrupt_rows_are_skipped_not_crashes(self):
        self.assertEqual(parse_athlete_ids(
            {"items": ["x", {"$ref": 3},
                       {"$ref": "http://x/athletes/7"},
                       {"$ref": "http://x/athletes/7"}]}), ["7"])
        self.assertEqual(parse_injuries({"injuries": ["x", None]}), [])
        athlete = parse_athlete({"id": 1, "position": "F", "team": "x",
                                 "jersey": "9", "age": float("inf")})
        self.assertIsNone(athlete["position"])
        self.assertEqual(athlete["jersey"], 9)
        self.assertIsNone(athlete["age"])

    def test_later_split_does_not_wipe_the_season_total(self):
        stats = parse_athlete_season_stats({"splits": {"categories": [
            {"stats": [{"name": "totalGoals", "value": 5}]},
            {"stats": [{"name": "totalGoals", "value": 0},
                       {"value": 1}, "x"]}]}})
        self.assertEqual(stats, {"goals": 5.0})

    def test_string_false_is_not_a_goal_and_no_self_assist(self):
        from ucl.espn import parse_key_events
        fake = {"scoringPlay": "false", "type": {"type": "goal"},
                "participants": [{"athlete": {"id": "1"}}]}
        self.assertEqual(parse_key_events({"keyEvents": [fake]}), [])
        goal = {"scoringPlay": True, "type": {"type": "goal"},
                "participants": [{"athlete": {"id": "1"}},
                                 {"athlete": {"id": "1"}}]}
        events = parse_key_events({"keyEvents": [goal]})
        self.assertEqual([e["event_type"] for e in events], ["goal"])

if __name__ == "__main__":
    unittest.main()


class TestShootoutGoals(unittest.TestCase):
    def test_shootout_conversion_is_not_goal_involvement(self):
        event = {"type": {"type": "penalty-shootout-goal"},
                 "scoringPlay": True,
                 "participants": [
                     {"athlete": {"id": 1, "displayName": "A"}},
                     {"athlete": {"id": 2, "displayName": "B"}}]}
        self.assertEqual(parse_key_events({"keyEvents": [event]}), [])
