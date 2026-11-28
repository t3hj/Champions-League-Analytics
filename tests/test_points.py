"""Tests for the UCL Fantasy points engine."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.points import fantasy_points


class TestFantasyPoints(unittest.TestCase):
    def test_forward(self):
        # Mbappé-like line: 5 apps, 5 starts, 6 goals, 2 assists,
        # 12 recoveries, no cards.
        stats = {
            "appearances": 5, "starts": 5, "minutes": 447,
            "goals": 6, "assists": 2, "recoveries": 12,
            "yellow_cards": 0, "red_cards": 0, "own_goals": 0,
            "clean_sheets": 2, "saves": 0, "goals_conceded": 8,
        }
        total, breakdown = fantasy_points(stats, "F")
        # 5 apps + 5 (60+) + 24 goals + 6 assists + 4 recoveries = 44
        self.assertEqual(total, 44)
        self.assertEqual(breakdown["goals"], 24)
        self.assertEqual(breakdown["assists"], 6)
        self.assertNotIn("clean sheets", breakdown)  # forwards get 0

    def test_midfielder_goal_worth_five(self):
        stats = {
            "appearances": 5, "starts": 5, "goals": 2, "assists": 1,
            "clean_sheets": 3, "recoveries": 6,
        }
        total, breakdown = fantasy_points(stats, "M")
        # 5 + 5 + 10 goals + 3 assists + 3 clean sheets + 2 recoveries = 28
        self.assertEqual(total, 28)
        self.assertEqual(breakdown["goals"], 10)
        self.assertEqual(breakdown["clean sheets"], 3)

    def test_goalkeeper(self):
        stats = {
            "appearances": 5, "starts": 5, "goals": 0, "assists": 0,
            "clean_sheets": 3, "saves": 9, "goals_conceded": 6,
            "penalties_saved": 1, "recoveries": 6,
        }
        total, breakdown = fantasy_points(stats, "G")
        # 5 + 5 + 12 CS + 3 saves + 5 pen save + 2 recoveries - 3 conceded = 29
        self.assertEqual(total, 29)
        self.assertEqual(breakdown["clean sheets"], 12)
        self.assertEqual(breakdown["saves"], 3)
        self.assertEqual(breakdown["goals conceded"], -3)

    def test_defender_with_cards(self):
        stats = {
            "appearances": 5, "starts": 4, "goals": 1, "assists": 0,
            "clean_sheets": 2, "yellow_cards": 1, "red_cards": 1,
            "own_goals": 1, "goals_conceded": 5, "recoveries": 9,
        }
        total, breakdown = fantasy_points(stats, "D")
        # 5 apps + 4 (60+) + 6 goal + 4 CS (2 * 4/5 = 1.6 -> 2, x4 = 8?)
        # clean sheets: 2 * 4/5 = 1.6 -> round 2 -> 2 * 4 = 8
        # recoveries 9 // 3 = 3; yellow -1; red -3; own goal -2;
        # goals conceded 5 // 2 = 2 -> -2
        # total = 5 + 4 + 6 + 8 + 3 - 1 - 3 - 2 - 2 = 18
        self.assertEqual(total, 18)
        self.assertEqual(breakdown["clean sheets"], 8)
        self.assertEqual(breakdown["red cards"], -3)

    def test_no_stats_is_zero(self):
        total, breakdown = fantasy_points({}, "F")
        self.assertEqual(total, 0)
        self.assertEqual(breakdown, {})

    def test_unknown_position_defaults_to_forward_goals(self):
        stats = {"appearances": 1, "starts": 1, "goals": 1}
        total, _ = fantasy_points(stats, None)
        self.assertEqual(total, 1 + 1 + 4)


if __name__ == "__main__":
    unittest.main()
