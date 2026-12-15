"""Tests for the projection model (offline, seeded cache)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.project import appearance_probability, expected_points, rank_players
from ucl.store import Store


def _seed(store):
    store.upsert_teams(
        [
            {"espn_id": "86", "name": "Real Madrid", "abbreviation": "RMA"},
            {"espn_id": "148", "name": "PSV Eindhoven", "abbreviation": "PSV"},
            {"espn_id": "83", "name": "Barcelona", "abbreviation": "BAR"},
        ],
        "uefa.champions",
    )
    store.upsert_standings(
        [
            {
                "espn_id": "86", "rank": 1, "played": 5, "wins": 5,
                "draws": 0, "losses": 0, "goals_for": 18,
                "goals_against": 8, "goal_difference": 10, "points": 15,
            },
            {
                "espn_id": "148", "rank": 30, "played": 5, "wins": 1,
                "draws": 1, "losses": 3, "goals_for": 4,
                "goals_against": 9, "goal_difference": -5, "points": 4,
            },
            {
                "espn_id": "83", "rank": 4, "played": 5, "wins": 4,
                "draws": 0, "losses": 1, "goals_for": 18,
                "goals_against": 7, "goal_difference": 11, "points": 12,
            },
        ],
        "uefa.champions",
    )
    store.upsert_matches(
        [
            {
                "espn_id": "m1", "league": "uefa.champions",
                "date": "2026-11-24T20:00Z", "home_id": "86",
                "home_name": "Real Madrid", "home_score": 5,
                "away_id": "148", "away_name": "PSV Eindhoven",
                "away_score": 1, "state": "post", "round": "League Phase",
            },
            {
                "espn_id": "m2", "league": "uefa.champions",
                "date": "2026-12-09T20:00Z", "home_id": "83",
                "home_name": "Barcelona", "home_score": None,
                "away_id": "86", "away_name": "Real Madrid",
                "away_score": None, "state": "pre", "round": "League Phase",
            },
            {
                "espn_id": "m3", "league": "uefa.champions",
                "date": "2026-11-04T20:00Z", "home_id": "887",
                "home_name": "AEK Athens", "home_score": 2,
                "away_id": "86", "away_name": "Real Madrid",
                "away_score": 3, "state": "post", "round": "League Phase",
            },
        ]
    )
    store.upsert_players(
        [
            {
                "espn_id": "231388", "name": "Kylian Mbappé",
                "position": "F", "position_name": "Forward",
                "team_id": "86", "jersey": 10, "age": 27,
            },
            {
                "espn_id": "999", "name": "Bench Warmer",
                "position": "M", "position_name": "Midfielder",
                "team_id": "86", "jersey": 30, "age": 20,
            },
        ]
    )
    store.upsert_player_stats(
        "231388",
        {
            "goals": 6, "assists": 2, "shots": 28, "shots_on_target": 16,
            "appearances": 5, "minutes": 447, "starts": 5,
            "recoveries": 12, "clean_sheets": 2,
        },
    )
    store.upsert_player_stats(
        "999",
        {
            "goals": 0, "assists": 0, "shots": 1, "shots_on_target": 0,
            "appearances": 2, "minutes": 25, "starts": 0,
            "recoveries": 1, "clean_sheets": 0,
        },
    )


class TestProjection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_appearance_probability(self):
        self.assertGreater(
            appearance_probability(
                {"appearances": 5, "starts": 5, "minutes": 450}), 0.85
        )
        self.assertLess(
            appearance_probability(
                {"appearances": 2, "starts": 0, "minutes": 30}), 0.55
        )
        self.assertAlmostEqual(
            appearance_probability({"appearances": 0, "starts": 0}), 0.15
        )

    def test_expected_points_striker_beats_bench_player(self):
        mbappe = {"espn_id": "231388", "position": "F", "team_id": "86"}
        bench = {"espn_id": "999", "position": "M", "team_id": "86"}
        total_m, breakdown_m = expected_points(
            self.store, mbappe, self.store.player_stats("231388")
        )
        total_b, _ = expected_points(
            self.store, bench, self.store.player_stats("999")
        )
        self.assertGreater(total_m, total_b)
        self.assertGreater(total_m, 4.0)  # appearance + goals at least
        self.assertEqual(breakdown_m["opponent"], "83")  # Barcelona next

    def test_no_fixture_returns_none(self):
        # PSV have no upcoming fixture in the seeded data.
        player = {"espn_id": "1", "position": "F", "team_id": "148"}
        total, breakdown = expected_points(self.store, player, {"appearances": 5})
        self.assertIsNone(total)
        self.assertIsNone(breakdown)

    def test_rank_players_orders_by_points(self):
        ranked = rank_players(self.store, limit=10)
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0]["player"]["name"], "Kylian Mbappé")
        self.assertGreater(
            ranked[0]["expected_points"], ranked[1]["expected_points"]
        )

    def test_watch_list(self):
        from ucl.picks import watch_list

        picks = watch_list(self.store, limit=10)
        self.assertEqual(len(picks), 2)
        self.assertIn("6 goals in 5 UCL games", picks[0]["reason"])
        self.assertIn("Barcelona", picks[0]["reason"])

    def test_out_player_excluded_from_projections(self):
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "OUT",
              "detail": "Ankle injury", "injury_type": "Ankle injury"}],
            "uefa.champions",
            source="api-football",
        )
        ranked = rank_players(self.store, limit=10)
        names = [r["player"]["name"] for r in ranked]
        self.assertNotIn("Kylian Mbappé", names)
        self.assertEqual(names, ["Bench Warmer"])

    def test_doubt_player_kept_but_flagged(self):
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "DOUBT",
              "detail": "Foot injury", "injury_type": "Foot injury"}],
            "uefa.champions",
            source="api-football",
        )
        ranked = rank_players(self.store, limit=10)
        self.assertEqual(len(ranked), 2)
        top = ranked[0]
        self.assertEqual(top["player"]["name"], "Kylian Mbappé")
        self.assertEqual(top["injury_status"], "DOUBT")
        self.assertIn("Foot injury", top["injury_detail"])
    def test_uefa_position_override_for_yamal(self):
        # Lamine Yamal is a forward in the ESPN pool but a
        # midfielder in the UEFA Fantasy game; the override must
        # apply so the pool, the XI and transfer checks agree
        # with the game.
        for pid, name in (("1001", "Lamine Yamal"), ("1002", "Test Winger")):
            self.store.upsert_players(
                [
                    {
                        "espn_id": pid, "name": name, "position": "F",
                        "position_name": "Forward", "team_id": "86",
                        "jersey": 19, "age": 18,
                    },
                ]
            )
            self.store.upsert_player_stats(
                pid,
                {
                    "goals": 4, "assists": 3, "shots": 20,
                    "shots_on_target": 10, "appearances": 5,
                    "minutes": 450, "starts": 5, "recoveries": 8,
                    "clean_sheets": 2,
                },
            )
        ranked = rank_players(self.store, limit=10)
        by_name = {e["player"]["name"]: e for e in ranked}
        self.assertEqual(by_name["Lamine Yamal"]["player"]["position"], "M")
        self.assertEqual(by_name["Test Winger"]["player"]["position"], "F")
        # Same stats, same fixture: the midfielder goal rate (5)
        # beats the forward rate (4), partly offset by the higher
        # forward prior in the shrinkage.
        self.assertGreater(
            by_name["Lamine Yamal"]["breakdown"]["goals"],
            by_name["Test Winger"]["breakdown"]["goals"],
        )


if __name__ == "__main__":
    unittest.main()


class TestShrinkageAndAvailability(unittest.TestCase):
    def test_small_sample_rate_is_shrunk(self):
        from ucl.project import shrunk_per90
        # 3 assists in 180 minutes is 1.5/90 raw; shrunk well below.
        self.assertLess(shrunk_per90(3, 180, "M", "assists"), 0.7)
        # Proven output over 540 minutes stays high.
        self.assertGreater(shrunk_per90(6, 540, "F", "goals"), 0.6)

    def test_appearance_probability_uses_minutes(self):
        regular = appearance_probability(
            {"appearances": 6, "starts": 6, "minutes": 520})
        cameo = appearance_probability(
            {"appearances": 2, "starts": 2, "minutes": 70})
        self.assertGreater(regular, cameo)
        self.assertLessEqual(regular, 0.98)
