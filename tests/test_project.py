"""Tests for the projection model (offline, seeded cache)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.project import (
    _league_averages,
    appearance_probability,
    clean_sheet_probability,
    expected_floor_points,
    expected_points,
    next_fixture,
    rank_players,
    team_attack,
    team_defence,
)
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
        # Corrupt counts answer instead of crashing or flattering.
        self.assertEqual(
            appearance_probability({"appearances": -2}), 0.15)
        self.assertLessEqual(
            appearance_probability(
                {"appearances": 2, "starts": 10, "minutes": 900}),
            0.98)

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

    def test_no_projection_for_a_fixture_his_club_is_not_in(self):
        # A stale team_id (or the wrong fixture handed in) used
        # to price the player as an away player in a match his
        # club is not playing.
        player = {"espn_id": "231388", "position": "F", "team_id": "86"}
        foreign = {"espn_id": "x", "home_id": "83", "away_id": "148"}
        total, breakdown = expected_points(
            self.store, player,
            {"appearances": 5, "starts": 5, "minutes": 450},
            fixture=foreign)
        self.assertIsNone(total)
        self.assertIsNone(breakdown)

    def test_corrupt_participation_profile_is_clamped(self):
        player = {"espn_id": "7", "position": "M", "team_id": "86"}
        stats = {"appearances": 5, "starts": 5, "minutes": 450}
        for profile in (
                {"appearance_probability": 2, "expected_minutes": 200,
                 "prob_60": 3},
                {"appearance_probability": float("nan"),
                 "expected_minutes": float("nan"),
                 "prob_60": float("nan")}):
            total, breakdown = expected_points(
                self.store, player, stats, participation=profile)
            self.assertTrue(total == total, profile)  # not NaN
            self.assertLessEqual(breakdown["appearance"], 2.0)

    def test_participation_profile_must_agree_with_itself(self):
        # Each field in range alone was not enough: 0% to play
        # with 90 expected minutes priced a full match of goals,
        # and a 0.9 chance of 60 minutes on 10 expected minutes
        # banked the 60-minute point on a cameo.
        player = {"espn_id": "231388", "position": "F", "team_id": "86"}
        stats = {"appearances": 5, "starts": 5, "minutes": 447,
                 "goals": 6, "assists": 2, "recoveries": 12}
        total, breakdown = expected_points(
            self.store, player, stats,
            participation={"appearance_probability": 0.0,
                           "expected_minutes": 90.0, "prob_60": 0.0})
        self.assertEqual(total, 0.0)
        self.assertEqual(breakdown["goals"], 0.0)
        _total, breakdown = expected_points(
            self.store, player, stats,
            participation={"appearance_probability": 1.0,
                           "expected_minutes": 10.0, "prob_60": 0.9})
        self.assertLess(breakdown["appearance"], 1.2)

    def test_projection_counts_recoveries_cards_and_conceded(self):
        # Recoveries score 1 per 3 and are worth ~1.5 pts a game
        # to a midfielder; omitting them (and yellow cards, and
        # the goals-conceded deduction) biased the XI forwards.
        mid = {"espn_id": "7", "position": "M", "team_id": "86"}
        total, breakdown = expected_points(
            self.store, mid,
            {"appearances": 5, "starts": 5, "minutes": 450,
             "goals": 1, "assists": 1, "recoveries": 25,
             "yellow_cards": 2, "red_cards": 1},
        )
        self.assertGreater(breakdown["recoveries"], 0.8)
        self.assertLess(breakdown["yellow cards"], 0)
        self.assertLess(breakdown["red cards"], 0)
        self.assertNotIn("goals conceded", breakdown)
        point_keys = ("appearance", "goals", "assists", "clean sheet",
                      "recoveries", "yellow cards", "red cards")
        self.assertAlmostEqual(
            total, sum(breakdown[k] for k in point_keys), places=2)
        defender = {"espn_id": "8", "position": "D", "team_id": "86"}
        _, def_breakdown = expected_points(
            self.store, defender,
            {"appearances": 5, "starts": 5, "minutes": 450,
             "recoveries": 20},
        )
        self.assertLess(def_breakdown["goals conceded"], 0)

    def test_team_rates_shrink_towards_league_average(self):
        # Real Madrid scored 8 in 2 finished seeded games (4.0 a
        # game raw) and conceded 3 (1.5 raw). Six matchdays is a
        # small sample, so both rates pull towards the league
        # average instead of standing raw.
        attack = team_attack(self.store, "86")["scored_per_game"]
        self.assertLess(attack, 4.0)
        self.assertGreater(attack, 1.5)
        defence = team_defence(self.store, "86")
        self.assertGreater(defence["clean_sheet_rate"], 0.0)
        self.assertLess(defence["clean_sheet_rate"], 0.3)

    def test_rate_cache_reused_within_a_run(self):
        cache = {}
        first = team_attack(self.store, "86", cache=cache)
        second = team_attack(self.store, "86", cache=cache)
        self.assertIs(first, second)
        # Without a cache the rate is recomputed, not shared.
        self.assertIsNot(team_attack(self.store, "86"), first)
        self.assertEqual(team_attack(self.store, "86"), first)

    def test_floor_points_model_the_games_floor(self):
        # Averaging exactly 3 recoveries is not 1 point a game:
        # floor(X/3) for Poisson(3) is about 0.66.
        self.assertEqual(expected_floor_points(0, 3), 0.0)
        self.assertAlmostEqual(expected_floor_points(3, 3), 0.66, places=2)
        self.assertLess(expected_floor_points(3, 3), 1.0)
        self.assertLess(expected_floor_points(6, 3), 2.0)
        self.assertGreater(expected_floor_points(6, 3),
                           expected_floor_points(3, 3))
        # Conceded: averaging 2 a game costs less than 1 a game.
        self.assertLess(expected_floor_points(2, 2), 1.0)
        self.assertGreater(expected_floor_points(2, 2), 0.5)

    def test_clean_sheet_probability_has_home_edge(self):
        home = clean_sheet_probability(self.store, "86", "83", True)
        away = clean_sheet_probability(self.store, "86", "83", False)
        self.assertGreater(home, away)

    def test_live_match_is_not_the_next_fixture(self):
        # A match already in progress is not a future scoring
        # chance; state != "post" used to price it as one.
        self.store.upsert_matches([{
            "espn_id": "live1", "league": "uefa.champions",
            "date": "2026-12-08T20:00Z", "home_id": "86",
            "home_name": "Real Madrid", "home_score": 1,
            "away_id": "148", "away_name": "PSV Eindhoven",
            "away_score": 0, "state": "in", "round": "League Phase",
        }])
        self.store.commit()
        fixture = next_fixture(self.store, "86")
        self.assertIsNotNone(fixture)
        self.assertEqual(fixture["state"], "pre")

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
        self.assertIn("6 goals in 5 UCL games this season", picks[0]["reason"])
        self.assertIn("Barcelona", picks[0]["reason"])

    def test_rank_limit_fractional_or_boolean_is_no_rows(self):
        self.assertEqual(rank_players(self.store, limit=1.9), [])
        self.assertEqual(rank_players(self.store, limit=True), [])

    def test_watch_list_limit_means_what_it_says(self):
        from ucl.picks import watch_list

        # limit=0 returned the whole top 10; a negative rank
        # limit sliced from the wrong end.
        self.assertEqual(watch_list(self.store, limit=0), [])
        self.assertEqual(rank_players(self.store, limit=-1), [])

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
        # The DOUBT discount scales points only: ids and the
        # home/away flag in the breakdown must survive untouched
        # (True * 0.8 = 0.8 is not a boolean).
        self.assertIsInstance(top["breakdown"]["is_home"], bool)
        self.assertEqual(top["breakdown"]["opponent"], "83")
        # The headline is the sum of the discounted parts:
        # positive parts scale by 0.8, negative by 1.2, so
        # discounting the total separately did not add up.
        parts = sum(
            top["breakdown"][key] for key in (
                "appearance", "goals", "assists", "clean sheet",
                "saves", "recoveries", "yellow cards", "red cards",
                "goals conceded") if key in top["breakdown"])
        self.assertAlmostEqual(top["expected_points"], parts, places=2)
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



    def test_goalkeeper_saves_scale_with_opponent_attack(self):
        # Same keeper, same minutes: the saves term was identical
        # against a 0.5-goals-a-game attack and a 3.0 one.
        player = {"name": "GK", "espn_id": "1", "team_id": "1",
                  "position": "G"}
        stats = {"appearances": 6, "starts": 6, "minutes": 540,
                 "saves": 24, "recoveries": 40, "goals": 0,
                 "assists": 0, "yellow_cards": 0, "red_cards": 0}
        part = {"appearance_probability": 0.97,
                "expected_minutes": 85.0, "prob_60": 0.95}
        fixture = {"espn_id": "f", "home_id": "1", "away_id": "2",
                   "date": "2027-01-20"}

        def cache(opp_attack):
            return {
                ("league", "uefa.champions"): {
                    "scored_per_game": 1.5, "conceded_per_game": 1.5},
                ("defence", "2", "uefa.champions"): {
                    "conceded_per_game": 1.5, "clean_sheet_rate": 0.3},
                ("defence", "1", "uefa.champions"): {
                    "conceded_per_game": 1.2, "clean_sheet_rate": 0.4},
                ("attack", "2", "uefa.champions"): {
                    "scored_per_game": opp_attack},
                ("attack", "1", "uefa.champions"): {
                    "scored_per_game": 1.5},
            }

        _, weak = expected_points(
            None, player, stats, fixture=fixture,
            participation=part, cache=cache(0.5))
        _, strong = expected_points(
            None, player, stats, fixture=fixture,
            participation=part, cache=cache(3.0))
        self.assertGreater(strong["saves"], weak["saves"])



    def test_stale_pre_fixture_is_not_the_next_fixture(self):
        # A "pre" fixture dated before a match the team has
        # since played is a leftover, not the next match.
        class FakeStore:
            def matches_for_team(self, team_id, league=None):
                return [
                    {"espn_id": "old-pre", "date": "2026-11-24",
                     "state": "pre", "home_id": "1", "away_id": "2"},
                    {"espn_id": "played", "date": "2026-12-09",
                     "state": "post", "home_id": "1", "away_id": "3",
                     "home_score": 1, "away_score": 0},
                    {"espn_id": "next", "date": "2027-01-20",
                     "state": "pre", "home_id": "1", "away_id": "4"},
                ]

        self.assertEqual(
            next_fixture(FakeStore(), "1")["espn_id"], "next")

    def test_self_fixture_is_not_the_next_fixture(self):
        # A club cannot play itself; the self-fixture was priced
        # as the next match, opponent and home factor included.
        class FakeStore:
            def matches_for_team(self, team_id, league=None):
                return [
                    {"espn_id": "self", "date": "2027-01-20",
                     "state": "pre", "home_id": "1", "away_id": "1"},
                    {"espn_id": "next", "date": "2027-01-21",
                     "state": "pre", "home_id": "1", "away_id": "4"},
                ]

        self.assertEqual(
            next_fixture(FakeStore(), "1")["espn_id"], "next")

    def test_missing_score_is_not_a_clean_sheet(self):
        # A finished match with no score counted as 0-0 in the
        # team rates: a clean sheet nobody kept.
        from ucl.project import _team_attack, _team_defence

        class FakeStore:
            def matches_for_team(self, team_id, league=None,
                                 finished_only=False, since=None):
                return [
                    {"home_id": "1", "away_id": "2",
                     "home_score": None, "away_score": None,
                     "state": "post", "date": "2026-11-24"},
                    {"home_id": "1", "away_id": "3",
                     "home_score": 2, "away_score": 1,
                     "state": "post", "date": "2026-12-09"},
                ]

            def standings(self, league):
                return [{"played": 6, "goals_for": 9}]

            def season_start(self, league=None):
                return "2026-08-01"

        defence = _team_defence(FakeStore(), "1", "uefa.champions")
        # One known game, 1 conceded, no clean sheet, shrunk
        # towards 1.5 over 3 prior games: (1 + 4.5) / 4.
        self.assertAlmostEqual(defence["conceded_per_game"], 1.375)
        self.assertAlmostEqual(
            defence["clean_sheet_rate"], 0.9 / 4)
        attack = _team_attack(FakeStore(), "1", "uefa.champions")
        self.assertAlmostEqual(
            attack["scored_per_game"], (2 + 4.5) / 4)

    def test_undated_fixture_is_not_the_next_fixture(self):
        class FakeStore:
            def matches_for_team(self, team_id, league=None):
                return [
                    {"espn_id": "dated", "date": "2027-01-20",
                     "state": "pre", "home_id": "1", "away_id": "2"},
                    {"espn_id": "undated", "date": None,
                     "state": "pre", "home_id": "1", "away_id": "3"},
                ]

        self.assertEqual(
            next_fixture(FakeStore(), "1")["espn_id"], "dated")


    def test_duplicated_match_does_not_move_team_rates(self):
        class Stub:
            def __init__(self, matches):
                self.matches = matches

            def matches_for_team(self, *args, **kwargs):
                return list(self.matches)

            def season_start(self, league=None):
                return "2026-09-01"

            def standings(self, league):
                return [{"played": 8, "goals_for": 12}]

        match = {"espn_id": "m1", "home_id": "1", "away_id": "2",
                 "home_score": 3, "away_score": 0,
                 "date": "2026-11-01"}
        once = team_defence(Stub([match]), "1")
        four = team_defence(Stub([match] * 4), "1")
        self.assertEqual(once, four)
        self.assertEqual(
            team_attack(Stub([match]), "1"),
            team_attack(Stub([match] * 4), "1"))
        # A team cannot play itself.
        self_match = dict(match, away_id="1")
        self.assertEqual(
            team_defence(Stub([self_match]), "1"),
            {"conceded_per_game": 1.5, "clean_sheet_rate": 0.3})

    def test_implausible_scoreline_is_missing_not_a_rate(self):
        from ucl.project import _team_attack, _team_defence

        class Stub:
            def matches_for_team(self, *args, **kwargs):
                return [{"espn_id": "m1", "home_id": "1",
                         "away_id": "2", "home_score": 100,
                         "away_score": 0, "date": "2026-11-01"}]

            def season_start(self, league=None):
                return "2026-09-01"

            def standings(self, league):
                return [{"played": 8, "goals_for": 12}]

        self.assertEqual(
            _team_attack(Stub(), "1", "uefa.champions"),
            {"scored_per_game": 1.5})
        self.assertEqual(
            _team_defence(Stub(), "2", "uefa.champions"),
            {"conceded_per_game": 1.5, "clean_sheet_rate": 0.3})

    def test_implausible_league_average_falls_back(self):
        class Stub:
            def __init__(self, rows):
                self.rows = rows

            def standings(self, league):
                return self.rows

        for rows in ([{"played": 8000, "goals_for": 36}],
                     [{"played": 8, "goals_for": 8000}]):
            self.assertEqual(
                _league_averages(Stub(rows), "uefa.champions"),
                {"scored_per_game": 1.5,
                 "conceded_per_game": 1.5})


    def test_fractional_standings_counts_are_no_table(self):
        class Stub:
            def standings(self, league):
                return [{"played": 2.5, "goals_for": 5},
                        {"played": 2.5, "goals_for": 5}]

        self.assertEqual(
            _league_averages(Stub(), "uefa.champions"),
            {"scored_per_game": 1.5, "conceded_per_game": 1.5})


class TestPositionAliases(unittest.TestCase):
    def test_feed_spellings_price_as_their_position(self):
        from ucl.project import uefa_position
        for raw, want in (("GK", "G"), (" g ", "G"), ("DEF", "D"),
                          ("Midfielder", "M"), ("FWD", "F"),
                          ("ST", "F"), (5, None), (None, None)):
            self.assertEqual(
                uefa_position({"name": "X", "position": raw}), want, raw)

if __name__ == "__main__":
    unittest.main()


class TestShrinkageAndAvailability(unittest.TestCase):
    def test_small_sample_rate_is_shrunk(self):
        from ucl.project import shrunk_per90
        # 3 assists in 180 minutes is 1.5/90 raw; shrunk well below.
        self.assertLess(shrunk_per90(3, 180, "M", "assists"), 0.7)
        # Proven output over 540 minutes stays high.
        self.assertGreater(shrunk_per90(6, 540, "F", "goals"), 0.6)

    def test_corrupt_total_cannot_price_a_twenty_goal_forward(self):
        from ucl.project import shrunk_per90
        # 99 goals in 90 minutes shrank to 20 per 90 and
        # named him captain of every XI.
        self.assertLessEqual(shrunk_per90(99, 90, "F", "goals"), 2.0)
        self.assertLessEqual(
            shrunk_per90(99, 90, "D", "yellow_cards"), 2.0)
        self.assertLessEqual(
            shrunk_per90(9999, 90, "M", "recoveries"), 25.0)

    def test_appearance_probability_uses_minutes(self):
        regular = appearance_probability(
            {"appearances": 6, "starts": 6, "minutes": 520})
        cameo = appearance_probability(
            {"appearances": 2, "starts": 2, "minutes": 70})
        self.assertGreater(regular, cameo)
        self.assertLessEqual(regular, 0.98)


class TestParticipation(unittest.TestCase):
    """A player who started every game he featured in, but
    featured in only half his team's games and was on the bench
    for the last two, must not project as a near-certain starter
    (the Phil Foden case: 3 starts / 3 apps / 229 mins, team
    played 6, bench in the last two)."""

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)
        # Real Madrid have played 6 UCL games this season.
        self.store.upsert_matches([
            {
                "espn_id": f"p{i}", "league": "uefa.champions",
                "date": date, "home_id": "86",
                "home_name": "Real Madrid", "home_score": 2,
                "away_id": "148", "away_name": "PSV Eindhoven",
                "away_score": 0, "state": "post", "round": "League Phase",
            }
            for i, date in enumerate(
                ("2026-09-01T20:00Z", "2026-10-01T20:00Z",
                 "2026-11-10T20:00Z", "2026-12-01T20:00Z"), start=1)
        ])
        self.store.upsert_players([
            {"espn_id": "777", "name": "Fringe Star", "position": "M",
             "position_name": "Midfielder", "team_id": "86",
             "jersey": 47, "age": 26},
            {"espn_id": "778", "name": "Ever Present", "position": "M",
             "position_name": "Midfielder", "team_id": "86",
             "jersey": 8, "age": 26},
        ])
        self.store.upsert_player_stats(
            "777",
            {"goals": 3, "assists": 1, "shots_on_target": 4,
             "appearances": 3, "minutes": 229, "starts": 3},
        )
        self.store.upsert_player_stats(
            "778",
            {"goals": 3, "assists": 1, "shots_on_target": 4,
             "appearances": 6, "minutes": 500, "starts": 6},
        )
        # Fringe Star: started the first three, bench since —
        # including the last two. Ever Present started all six.
        # Seeded team games: m1 (24 Nov), m3 (4 Nov) plus p1-p4;
        # newest three are p4 (Dec), m1 (24 Nov), p3 (10 Nov).
        for match_id, date, starter in (
            ("p1", "2026-09-01T20:00Z", True),
            ("p2", "2026-10-01T20:00Z", True),
            ("p3", "2026-11-10T20:00Z", True),
            ("m1", "2026-11-24T20:00Z", False),
            ("p4", "2026-12-01T20:00Z", False),
        ):
            self.store.record_player_start("777", match_id, date, starter)
        for match_id, date in (
            ("p1", "2026-09-01T20:00Z"), ("p2", "2026-10-01T20:00Z"),
            ("m3", "2026-11-04T20:00Z"), ("p3", "2026-11-01T20:00Z"),
            ("m1", "2026-11-24T20:00Z"), ("p4", "2026-12-01T20:00Z"),
        ):
            self.store.record_player_start("778", match_id, date, True)
        self.store.commit()

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_fringe_player_not_a_certain_starter(self):
        from ucl.project import participation_profile

        fringe = participation_profile(
            self.store,
            {"espn_id": "777", "team_id": "86"},
            self.store.player_stats("777"),
        )
        regular = participation_profile(
            self.store,
            {"espn_id": "778", "team_id": "86"},
            self.store.player_stats("778"),
        )
        self.assertEqual(fringe["team_games"], 6)
        self.assertEqual(fringe["recent_starts"], 1)
        self.assertEqual(fringe["recent_games"], 3)
        self.assertLess(fringe["appearance_probability"], 0.55)
        self.assertLess(fringe["expected_minutes"], 45)
        self.assertGreater(regular["appearance_probability"], 0.85)
        self.assertGreater(regular["expected_minutes"], 70)

        from ucl.scout import rotation_risk

        label, detail = rotation_risk(self.store, "777")
        self.assertEqual(label, "HIGH")
        self.assertIn("started 1 of last 3", detail)
        self.assertIn("229 minutes in 6 team games", detail)

    def test_one_team_roster_does_not_bench_the_opponents(self):
        # 23 records is one squad. At the old >=22 bar that
        # roster counted as complete, so a player from the
        # other team with no record read as benched in all
        # three recent games instead of unknown.
        from ucl.project import participation_profile

        matches = [
            {"espn_id": str(i), "date": "2026-09-0%d" % i,
             "home_id": "1", "away_id": "2"}
            for i in (1, 2, 3)]
        profile = participation_profile(
            self.store,
            {"espn_id": "9", "team_id": "1"},
            {"appearances": 3, "starts": 3, "minutes": 270},
            team_matches=matches,
            starts_by_match={"1": True},
            roster_counts={"1": 23, "2": 23, "3": 23},
        )
        # Only the game he has a record for is known.
        self.assertEqual(profile["recent_games"], 1)
        self.assertEqual(profile["recent_starts"], 1)

    def test_fringe_player_projects_below_regular(self):
        ranked = rank_players(self.store, limit=10)
        by_name = {e["player"]["name"]: e for e in ranked}
        self.assertLess(
            by_name["Fringe Star"]["expected_points"],
            by_name["Ever Present"]["expected_points"],
        )
        self.assertLess(by_name["Fringe Star"]["expected_points"], 3.5)


class TestWatchListReasons(unittest.TestCase):
    def test_rotation_risk_reason_can_fire(self):
        from unittest import mock

        from ucl import picks

        entry = {
            "player": {"team_id": "1", "name": "Fringe"},
            "stats": {"goals": 0, "assists": 5, "appearances": 0,
                      "shots_on_target": 9},
            "fixture": {"home_id": "1", "away_id": "2",
                        "home_name": "A", "away_name": "B"},
            "team_name": "A", "expected_points": 5.0,
            "participation": {"recent_games": 3, "recent_starts": 0,
                              "minutes": 20, "team_games": 6},
            "injury_status": None, "injury_detail": None,
        }
        with mock.patch.object(picks, "rank_players",
                               return_value=[entry]):
            result = picks.watch_list(None, limit=1)
        reason = result[0]["reason"]
        self.assertIn("rotation risk", reason)
        self.assertIn("started 0 of last 3", reason)
        # No appearances: assists/shots are a feed glitch, not a reason.
        self.assertNotIn("assists", reason)
        self.assertNotIn("shots on target", reason)


class TestUefaPosition(unittest.TestCase):
    def test_overrides_beat_the_espn_position_everywhere(self):
        from ucl.project import uefa_position

        # ESPN lists these three as forwards; UEFA Fantasy lists
        # them as midfielders, so their goals are worth 5, not 4.
        for name in ("Lamine Yamal", "Raphinha", "Désiré Doué"):
            self.assertEqual(
                uefa_position({"name": name, "position": "F"}), "M", name)
        for name in ("lamine yamal", "Desire Doue", "Raphinha ",
                     "DÉSIRÉ  DOUÉ"):
            self.assertEqual(
                uefa_position({"name": name, "position": "F"}),
                "M", name)
        self.assertEqual(
            uefa_position({"name": "Harry Kane", "position": "F"}), "F")
        self.assertIsNone(uefa_position({"name": "Unknown"}))
        self.assertIsNone(uefa_position(None))


class TestFractionalCountsAndUnknownPosition(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_fractional_goals_are_no_goals_in_the_projection(self):
        # 2.9 goals priced a forward above a real 2-goal forward
        # here while the points engine read it as corrupt.
        from ucl.project import shrunk_per90

        self.assertLess(shrunk_per90(2.9, 90, "F", "goals"),
                        shrunk_per90(2, 90, "F", "goals"))
        self.assertEqual(
            appearance_probability(
                {"appearances": 2.9, "starts": 2, "minutes": 180}),
            0.15)

    def test_unknown_position_gets_no_projection(self):
        player = {"espn_id": "7", "position": "?", "team_id": "86"}
        total, breakdown = expected_points(
            self.store, player,
            {"appearances": 5, "starts": 5, "minutes": 450,
             "assists": 5, "recoveries": 25})
        self.assertIsNone(total)
        self.assertIsNone(breakdown)


class TestRound21FlooredMixture(unittest.TestCase):
    def test_floor_terms_are_conditional_on_playing(self):
        # Same 45 expected minutes two ways: certain to play
        # 45, or 50% to play 90. The floor is nonlinear, so
        # the mixture earns more recovery points (and risks
        # more conceded deductions) than the certain half-game
        # the old unconditional mean priced both as.
        import tempfile

        from ucl.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "t.db"))
            _seed(store)
            defender = {"espn_id": "8", "position": "D",
                        "team_id": "86"}
            stats = {"appearances": 5, "starts": 5,
                     "minutes": 450, "recoveries": 30}
            certain = {"appearance_probability": 1.0,
                       "expected_minutes": 45.0, "prob_60": 0.0}
            mixture = {"appearance_probability": 0.5,
                       "expected_minutes": 45.0, "prob_60": 0.5}
            _, certain_b = expected_points(
                store, defender, stats, participation=certain)
            _, mixture_b = expected_points(
                store, defender, stats, participation=mixture)
            self.assertGreater(mixture_b["recoveries"],
                               certain_b["recoveries"])
            self.assertLess(mixture_b["goals conceded"],
                            certain_b["goals conceded"])
            store.close()


class TestRound21FutureBan(unittest.TestCase):
    def test_one_yellow_from_a_ban_discounts_later_matchdays(self):
        # Three yellows: one more next matchday and he misses
        # the one after. The future XI priced him as certain.
        import tempfile

        from ucl.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp) / "t.db"))
            _seed(store)
            stats = dict(store.player_stats("231388"))
            stats["yellow_cards"] = 3
            store.upsert_player_stats("231388", stats)

            def mbappe(**kwargs):
                ranked = rank_players(store, limit=10, **kwargs)
                return next(
                    r for r in ranked
                    if r["player"]["espn_id"] == "231388")

            now = mbappe()
            ahead1 = mbappe(current_availability=False,
                            matchdays_ahead=1)
            ahead2 = mbappe(current_availability=False,
                            matchdays_ahead=2)
            self.assertNotIn("ban_probability", now["breakdown"])
            self.assertGreater(
                ahead1["breakdown"]["ban_probability"], 0.05)
            self.assertLess(ahead1["expected_points"],
                            now["expected_points"])
            # Banned for +2 only if the first threshold yellow
            # lands in +1, so the discount shrinks with distance.
            self.assertLess(
                ahead2["breakdown"]["ban_probability"],
                ahead1["breakdown"]["ban_probability"])
            store.close()
