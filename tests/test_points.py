"""Tests for the UCL Fantasy points engine."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.models import PlayerSeasonStats
from ucl.points import expected_floor_points, fantasy_points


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
        # 5 apps + 5 (60+) + 24 goals + 6 assists + recoveries.
        # Recoveries floor per match, not on the season total:
        # 12 over 5 games is 2.4 a game, worth about 0.47 points
        # a game in expectation, so 2.3 — not 12 // 3 = 4.
        self.assertEqual(total, 42.3)
        self.assertEqual(breakdown["recoveries"], 2.3)
        self.assertEqual(breakdown["goals"], 24)
        self.assertEqual(breakdown["assists"], 6)
        self.assertNotIn("clean sheets", breakdown)  # forwards get 0

    def test_midfielder_goal_worth_five(self):
        stats = {
            "appearances": 5, "starts": 5, "goals": 2, "assists": 1,
            "clean_sheets": 3, "recoveries": 6,
        }
        total, breakdown = fantasy_points(stats, "M")
        # 5 + 5 + 10 goals + 3 assists + 3 clean sheets + 0.6
        # recoveries (6 over 5 games, floored per match) = 26.6
        self.assertEqual(total, 26.6)
        self.assertEqual(breakdown["goals"], 10)
        self.assertEqual(breakdown["clean sheets"], 3)

    def test_goalkeeper(self):
        stats = {
            "appearances": 5, "starts": 5, "goals": 0, "assists": 0,
            "clean_sheets": 3, "saves": 9, "goals_conceded": 6,
            "penalties_saved": 1, "recoveries": 6,
        }
        total, breakdown = fantasy_points(stats, "G")
        # 5 + 5 + 12 CS + 1.4 saves + 5 pen save + 0.6 recoveries
        # - 1.9 conceded = 27.1 (floored terms estimated per
        # match from the totals, not floored on the totals)
        self.assertEqual(total, 27.1)
        self.assertEqual(breakdown["clean sheets"], 12)
        self.assertEqual(breakdown["saves"], 1.4)
        self.assertEqual(breakdown["goals conceded"], -1.9)

    def test_defender_with_cards(self):
        stats = {
            "appearances": 5, "starts": 4, "goals": 1, "assists": 0,
            "clean_sheets": 2, "yellow_cards": 1, "red_cards": 1,
            "own_goals": 1, "goals_conceded": 5, "recoveries": 9,
        }
        total, breakdown = fantasy_points(stats, "D")
        # Clean sheets scale by starts/apps without rounding the
        # count first: 2 * 4/5 = 1.6 sheets x 4 = 6.4 points.
        # Rounding to 2 sheets invented 1.6 points.
        # total = 5 + 4 + 6 + 6.4 + 1.4 recoveries - 1.4 conceded
        #         - 1 yellow - 3 red - 2 own goal = 15.4
        self.assertEqual(total, 15.4)
        self.assertEqual(breakdown["clean sheets"], 6.4)
        self.assertEqual(breakdown["red cards"], -3)

    def test_no_stats_is_zero(self):
        total, breakdown = fantasy_points({}, "F")
        self.assertEqual(total, 0)
        self.assertEqual(breakdown, {})

    def test_unknown_position_is_not_a_forward(self):
        stats = {"appearances": 1, "starts": 1, "goals": 1}
        total, _ = fantasy_points(stats, None)
        self.assertEqual(total, 1 + 1)



class TestPointsHardening(unittest.TestCase):
    def test_saves_are_goalkeeper_points_only(self):
        stats = {"appearances": 1, "starts": 1, "saves": 9,
                 "penalties_saved": 1}
        total, breakdown = fantasy_points(stats, "F")
        self.assertEqual(total, 2)
        self.assertNotIn("saves", breakdown)
        self.assertNotIn("penalties saved", breakdown)

    def test_starts_cannot_exceed_appearances(self):
        stats = {"appearances": 1, "starts": 5, "clean_sheets": 1}
        total, breakdown = fantasy_points(stats, "D")
        self.assertEqual(breakdown["60+ minutes"], 1)
        self.assertEqual(breakdown["clean sheets"], 4)
        self.assertEqual(total, 6)

    def test_bad_counts_score_nothing(self):
        stats = {"appearances": -2, "starts": -1, "goals": -1,
                 "clean_sheets": float("nan")}
        total, breakdown = fantasy_points(stats, "D")
        self.assertEqual(total, 0)
        self.assertEqual(breakdown, {})

    def test_floor_points_at_a_large_mean(self):
        # exp(-300) underflows, so a pmf built from zero returned
        # 0 here; the mean is 300, so about 100 points a game.
        self.assertAlmostEqual(expected_floor_points(300, 3), 99.67, places=1)
        self.assertEqual(expected_floor_points(float("nan"), 3), 0.0)
        self.assertEqual(expected_floor_points(3, 0), 0.0)
        # A corrupt huge mean must answer, not hang the export.
        self.assertAlmostEqual(
            expected_floor_points(100000, 3), 33333.0, places=0)

    def test_clean_sheets_capped_at_appearances(self):
        total, breakdown = fantasy_points(
            {"appearances": 5, "starts": 5, "clean_sheets": 99}, "D")
        self.assertEqual(breakdown["clean sheets"], 20.0)
        self.assertEqual(total, 30.0)



    def test_no_appearances_no_sixty_minute_or_clean_sheet_points(self):
        total, breakdown = fantasy_points(
            {"appearances": 0, "starts": 3, "clean_sheets": 2}, "D")
        self.assertEqual(total, 0)
        self.assertEqual(breakdown, {})

    def test_no_appearances_no_goals_assists_or_cards_either(self):
        # The starts/clean-sheet gate left goals, assists and
        # cards scoring against zero appearances.
        total, breakdown = fantasy_points(
            {"appearances": 0, "goals": 2, "assists": 1,
             "yellow_cards": 1, "own_goals": 1, "saves": 9,
             "penalties_saved": 1}, "G")
        self.assertEqual(total, 0)
        self.assertEqual(breakdown, {})


class TestCorruptCounts(unittest.TestCase):
    def test_boolean_counts_are_no_counts(self):
        total, _ = fantasy_points(
            {"appearances": True, "starts": True, "goals": True}, "F")
        self.assertEqual(total, 0)
        self.assertEqual(expected_floor_points(3, True), 0.0)
        self.assertEqual(expected_floor_points(3, 2.9), 0.0)

    def test_position_aliases_price_as_their_position(self):
        stats = {"appearances": 1, "starts": 1, "clean_sheets": 1}
        for pos in ("G", " g ", "GK", "Goalkeeper"):
            total, breakdown = fantasy_points(stats, pos)
            self.assertEqual(breakdown["clean sheets"], 4, pos)

    def test_full_position_names_price_as_their_position(self):
        stats = {"appearances": 1, "starts": 1, "goals": 1,
                 "clean_sheets": 1}
        for pos, goals, clean in (("Defender", 6, 4),
                                  ("Midfielder", 5, 1),
                                  ("Forward", 4, 0), ("ST", 4, 0)):
            _, breakdown = fantasy_points(stats, pos)
            self.assertEqual(breakdown["goals"], goals, pos)
            self.assertEqual(
                breakdown.get("clean sheets", 0), clean, pos)

    def test_detailed_positions_price_as_their_position(self):
        # A "CB" scored no clean-sheet points and a
        # "Striker" no goal points beside their D/F twins,
        # and neither was a squad position at all.
        stats = {"appearances": 1, "starts": 1, "goals": 1,
                 "clean_sheets": 1}
        for pos, goals, clean in (
                ("CB", 6, 4), ("Centre-Back", 6, 4),
                ("LWB", 6, 4), ("CDM", 5, 1), ("CAM", 5, 1),
                ("Defensive Midfielder", 5, 1),
                ("Striker", 4, 0), ("CF", 4, 0),
                ("Goal Keeper", 6, 4)):
            _, breakdown = fantasy_points(stats, pos)
            self.assertEqual(breakdown["goals"], goals, pos)
            self.assertEqual(
                breakdown.get("clean sheets", 0), clean, pos)

    def test_per_90_corrupt_is_none_not_infinite(self):
        self.assertIsNone(PlayerSeasonStats(
            espn_id="1", minutes=900, goals=float("inf")).per_90)
        self.assertIsNone(PlayerSeasonStats(
            espn_id="1", minutes="many", goals=9).per_90)
        self.assertIsNone(PlayerSeasonStats(
            espn_id="1", minutes=900, goals=-9).per_90)
        self.assertEqual(PlayerSeasonStats(
            espn_id="1", minutes=900, goals=9).per_90["goals"], 0.9)


    def test_unknown_position_goals_are_not_forward_goals(self):
        total, breakdown = fantasy_points(
            {"appearances": 1, "starts": 1, "goals": 2}, "X")
        self.assertNotIn("goals", breakdown)
        self.assertEqual(total, 2)

    def test_fractional_clean_sheets_score_nothing(self):
        _, breakdown = fantasy_points(
            {"appearances": 2, "starts": 2, "clean_sheets": 1.5}, "D")
        self.assertNotIn("clean sheets", breakdown)

    def test_fractional_counts_score_nothing(self):
        total, breakdown = fantasy_points(
            {"appearances": 1, "goals": 2.9}, "F")
        self.assertNotIn("goals", breakdown)


    def test_card_counts_are_bounded_by_appearances(self):
        total, breakdown = fantasy_points(
            {"appearances": 1, "starts": 1, "yellow_cards": 99,
             "red_cards": 99}, "F")
        self.assertEqual(breakdown["yellow cards"], -2)
        self.assertEqual(breakdown["red cards"], -3)
        self.assertEqual(total, -3)

    def test_every_count_is_bounded_by_appearances(self):
        # Cards were bounded but nothing else was: 99 goals
        # in one appearance scored 396, 99 penalty saves
        # 495, 9,999 recoveries over three thousand.
        _, breakdown = fantasy_points(
            {"appearances": 1, "starts": 1, "goals": 99,
             "assists": 99, "own_goals": 99,
             "penalties_missed": 99, "recoveries": 9999}, "F")
        self.assertEqual(breakdown["goals"], 8 * 4)
        self.assertEqual(breakdown["assists"], 8 * 3)
        self.assertEqual(breakdown["own goals"], -8)
        self.assertEqual(breakdown["penalties missed"], -8)
        self.assertLess(breakdown["recoveries"], 21)
        _, breakdown = fantasy_points(
            {"appearances": 1, "starts": 1,
             "penalties_saved": 99, "saves": 9999,
             "goals_conceded": 99}, "G")
        self.assertEqual(breakdown["penalties saved"], 20)
        self.assertLess(breakdown["saves"], 11)
        self.assertGreater(breakdown["goals conceded"], -11)
        # A real haul is untouched.
        _, breakdown = fantasy_points(
            {"appearances": 6, "starts": 6, "goals": 9}, "F")
        self.assertEqual(breakdown["goals"], 36)
        # Appearances themselves are bounded: a corrupt
        # billion scaled every term above with it.
        total, breakdown = fantasy_points(
            {"appearances": 10 ** 9, "starts": 10 ** 9,
             "goals": 10 ** 9}, "F")
        self.assertEqual(breakdown["appearances"], 25)
        self.assertLess(total, 1000)

class TestSidedPositionSpellings(unittest.TestCase):
    def test_sided_and_full_positions_price(self):
        # LCB/Left-Back/Holding Midfielder/Inside Forward
        # priced as no position beside their D/M/F twins.
        stats = {"appearances": 1, "starts": 1, "goals": 1,
                 "clean_sheets": 1}
        for position, total in (
                ("Keeper", 12), ("Left-Back", 12),
                ("LCB", 12), ("Fullback", 12),
                ("Holding Midfielder", 8), ("LDM", 8),
                ("Inside Forward", 6), ("FW", 6),
                ("Winger", 2)):
            self.assertEqual(
                fantasy_points(stats, position)[0], total,
                position)


class TestPositionSpellingNormalisation(unittest.TestCase):
    def test_hyphen_spacing_and_role_spellings_price(self):
        # "Centre  Back", "Inside-Forward", "Goalie" and
        # "G.K." priced as no position beside their twins;
        # a combined label spanning two lines stays unknown.
        stats = {"appearances": 1, "starts": 1, "goals": 1,
                 "clean_sheets": 1}
        for position, total in (
                ("Centre  Back", 12), ("Left Centre-Back", 12),
                ("Left Wing Back", 12), ("Centre-Half", 12),
                ("Goalie", 12), ("Sweeper Keeper", 12),
                ("G.K.", 12), ("LB/LWB", 12),
                ("Defensive-Midfielder", 8),
                ("Left Midfield", 8), ("Holding Midfield", 8),
                ("Inside-Forward", 6), ("(ST)", 6),
                ("Deep-Lying Forward", 6), ("Target Man", 6),
                ("DM/CB", 2), ("Winger", 2),
                ("GK (Goalkeeper)", 12), ("Goalkeeper (GK)", 12),
                ("Centre-Back (CB)", 12), ("Left Fullback", 12),
                ("Right Wingback", 12), ("GK:", 12),
                ("Central Attacking Midfielder", 8),
                ("Left Defensive Midfielder", 8),
                ("Striker (FWD)", 6),
                ("Defensive Mid", 8), ("Attacking Mid", 8),
                ("Left Mid", 8), ("Holding Mid", 8),
                ("GKP", 12), ("WB", 12),
                ("Central Defender", 12), ("Wide Defender", 12),
                ("Inverted Full Back", 12), ("CCB", 12),
                ("Right-sided Centre Back", 12),
                ("Left-sided Midfielder", 8),
                ("Deep-Lying Playmaker", 8),
                ("Ball-Winning Midfielder", 8),
                ("Box-to-Box Midfield", 8),
                ("Shadow Striker", 6), ("False 9", 6),
                ("Wide Forward", 6), ("Shot Stopper", 12),
                ("Netminder", 12), ("Goalkeepers", 12),
                ("Outside Back", 12),
                ("Ball-Playing Centre Back", 12),
                ("Centre Half Back", 12), ("DC", 12),
                ("WBL", 12), ("SB", 12), ("Centre Backs", 12),
                ("Attacking Central Midfielder", 8),
                ("Left Central Midfield", 8),
                ("Deep Midfielder", 8), ("Regista", 8),
                ("Mezzala", 8), ("Trequartista", 8),
                ("Anchor Man", 8), ("Number 6", 8),
                ("No. 10", 8), ("Half Back", 8),
                ("DMC", 8), ("AMC", 8), ("OMF", 8),
                ("Midfielders", 8),
                ("Inside Left", 6), ("Number 9", 6),
                ("No. 9", 6), ("Front Man", 6),
                ("Poacher", 6), ("Strikers", 6),
                ("CB (captain)", 12), ("Striker (loan)", 6),
                ("GK (vice-captain)", 12),
                ("Midfielder (injured)", 8),
                ("LB & LWB", 12), ("LB|LWB", 12),
                ("LB; LWB", 12), ("LB + LWB", 12),
                ("LB or LWB", 12), ("Out and Out Striker", 6),
                ("Number 1", 12), ("No. 1", 12),
                ("Custodian", 12), ("Shotstopper", 12),
                ("Number 2", 12), ("Number 5", 12),
                ("Inverted Left Back", 12),
                ("Attacking Right Back", 12),
                ("Overlapping Left Back", 12),
                ("Cover Centre Back", 12),
                ("Deep-Lying Midfielder", 8),
                ("Anchor Midfielder", 8), ("Double Pivot", 8),
                ("B2B", 8), ("F9", 6),
                ("Pressing Striker", 6),
                ("CB captain", 12), ("captain CB", 12),
                ("loan striker", 6), ("GK vice-captain", 12),
                ("injured midfielder", 8),
                ("position: CB", 12), ("CB {captain}", 12),
                ("'CB'", 12), ("CB!", 12),
                ("Wide Centre Back", 12),
                ("Modern Fullback", 12), ("Anchor", 8),
                ("DLP", 8), ("Deep Playmaker", 8),
                ("Creative Midfielder", 8),
                ("Ball Winner", 8), ("Left Half", 8),
                ("No.10", 8), ("#10", 8), ("#9", 6),
                ("GK (ST)", 2), ("DM/CB", 2),
                ("Winger (LW)", 2)):
            self.assertEqual(
                fantasy_points(stats, position)[0], total,
                position)


class TestExoticStatSpellings(unittest.TestCase):
    def test_exotic_goals_are_no_goals(self):
        # float() read "1_0" goals as ten and priced 32
        # points; a plain decimal string still counts.
        stats = {"appearances": 1, "minutes": 90, "goals": "1_0"}
        self.assertEqual(fantasy_points(stats, "F")[0], 1.0)
        stats["goals"] = "١٠"
        self.assertEqual(fantasy_points(stats, "F")[0], 1.0)
        stats["goals"] = "10"
        self.assertEqual(fantasy_points(stats, "F")[0], 33.0)


class TestDashboardPositionParity(unittest.TestCase):
    def test_dashboard_poskey_carries_every_python_alias(self):
        # The dashboard mirror had drifted 44 aliases behind
        # points.py: a stored "Sweeper"/"False Nine"/"DMF"
        # row was dropped on load beside its Python twin.
        from ucl.points import POSITION_ALIASES, _position_key
        html = (Path(__file__).resolve().parents[1]
                / "docs" / "index.html").read_text()
        block = html[html.index("function posKey"):
                     html.index("var F_EXTRA_COST")]
        for name, pos in POSITION_ALIASES.items():
            key = _position_key(name)
            self.assertTrue(
                f'"{key}": "{pos}"' in block
                or f'{key}: "{pos}"' in block, name)


if __name__ == "__main__":
    unittest.main()
