"""Tests for elimination tracking (offline, seeded cache)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.elimination import (
    eliminated_teams,
    league_phase_complete,
    team_status,
    zone_label,
)
from ucl.store import Store


def _standing(espn_id, rank, played, points=0):
    return {
        "espn_id": espn_id, "rank": rank, "played": played,
        "wins": 0, "draws": 0, "losses": 0, "goals_for": 0,
        "goals_against": 0, "goal_difference": 0, "points": points,
    }


def _seed(store, played=5):
    teams = [{"espn_id": str(i), "name": f"Team {i}", "abbreviation": f"T{i}"}
             for i in range(1, 37)]
    store.upsert_teams(teams, "uefa.champions")
    store.upsert_standings(
        [_standing(str(i), i, played,
                   points=min(3 * played, 37 - i))
         for i in range(1, 37)],
        "uefa.champions",
    )


class TestElimination(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_league_phase_in_progress(self):
        _seed(self.store, played=5)
        self.assertFalse(league_phase_complete(self.store))
        self.assertEqual(team_status(self.store, "1"), ("active", "round of 16 zone"))
        self.assertEqual(team_status(self.store, "12"), ("active", "knockout play-off zone"))
        self.assertEqual(team_status(self.store, "30"), ("active", "in the elimination zone"))
        # Bottom teams are already mathematically out in this seed:
        # team 36 has 1 pt, max 10, with 26 teams already above 10.
        self.assertEqual(team_status(self.store, "36")[0], "eliminated")
        self.assertTrue(eliminated_teams(self.store))
        self.assertEqual(zone_label(self.store, "1"), "R16")
        self.assertEqual(zone_label(self.store, "12"), "PO")
        self.assertEqual(zone_label(self.store, "30"), "ZONE")

    def test_league_phase_complete_eliminates_bottom_12(self):
        _seed(self.store, played=8)
        self.assertTrue(league_phase_complete(self.store))
        self.assertEqual(team_status(self.store, "8")[0], "active")
        self.assertEqual(team_status(self.store, "24")[0], "active")
        self.assertEqual(team_status(self.store, "25")[0], "eliminated")
        self.assertEqual(team_status(self.store, "36")[0], "eliminated")
        self.assertEqual(len(eliminated_teams(self.store)), 12)
        self.assertEqual(zone_label(self.store, "30"), "OUT")

    def test_knockout_tie_loser_eliminated(self):
        _seed(self.store, played=8)
        # Round of 16, two legs: Team 1 beats Team 9 3-1 on aggregate.
        self.store.upsert_matches(
            [
                {
                    "espn_id": "k1", "league": "uefa.champions",
                    "date": "2027-03-09T20:00Z", "home_id": "9",
                    "home_name": "Team 9", "home_score": 1,
                    "away_id": "1", "away_name": "Team 1",
                    "away_score": 1, "state": "post", "round": "Round of 16",
                },
                {
                    "espn_id": "k2", "league": "uefa.champions",
                    "date": "2027-03-16T20:00Z", "home_id": "1",
                    "home_name": "Team 1", "home_score": 2,
                    "away_id": "9", "away_name": "Team 9",
                    "away_score": 0, "state": "post", "round": "Round of 16",
                },
            ]
        )
        self.assertEqual(team_status(self.store, "9")[0], "eliminated")
        self.assertIn("lost the tie (1-3 on aggregate)", team_status(self.store, "9")[1])
        self.assertEqual(team_status(self.store, "1")[0], "active")

    def test_tie_loser_out_even_if_table_corrupt(self):
        # A decided tie is elimination on its own evidence:
        # one duplicated rank kept the round-of-16 loser
        # "active" because the table no longer read complete.
        _seed(self.store, played=8)
        self.store.upsert_standings(
            [_standing("36", 1, 8, points=0)], "uefa.champions")
        self.assertFalse(league_phase_complete(self.store))
        self.store.upsert_matches([
            {"espn_id": "k1", "league": "uefa.champions",
             "date": "2027-03-09T20:00Z", "home_id": "9",
             "home_name": "Team 9", "home_score": 1,
             "away_id": "1", "away_name": "Team 1",
             "away_score": 1, "state": "post",
             "round": "Round of 16"},
            {"espn_id": "k2", "league": "uefa.champions",
             "date": "2027-03-16T20:00Z", "home_id": "1",
             "home_name": "Team 1", "home_score": 2,
             "away_id": "9", "away_name": "Team 9",
             "away_score": 0, "state": "post",
             "round": "Round of 16"},
        ])
        self.assertEqual(team_status(self.store, "9")[0],
                         "eliminated")
        self.assertEqual(team_status(self.store, "1")[0], "active")

    def test_legs_with_round_name_variants_are_one_tie(self):
        _seed(self.store, played=8)
        self.store.upsert_matches([
            {"espn_id": "k1", "league": "uefa.champions",
             "date": "2027-03-09T20:00Z", "home_id": "9",
             "home_name": "Team 9", "home_score": 0,
             "away_id": "1", "away_name": "Team 1",
             "away_score": 2, "state": "post",
             "round": "Round of 16"},
            {"espn_id": "k2", "league": "uefa.champions",
             "date": "2027-03-16T20:00Z", "home_id": "1",
             "home_name": "Team 1", "home_score": 1,
             "away_id": "9", "away_name": "Team 9",
             "away_score": 0, "state": "post",
             "round": "round  of 16"},
        ])
        self.assertEqual(team_status(self.store, "9")[0], "eliminated")

    def test_tied_aggregate_stays_active(self):
        _seed(self.store, played=8)
        self.store.upsert_matches(
            [
                {
                    "espn_id": "k1", "league": "uefa.champions",
                    "date": "2027-03-09T20:00Z", "home_id": "9",
                    "home_name": "Team 9", "home_score": 1,
                    "away_id": "1", "away_name": "Team 1",
                    "away_score": 1, "state": "post", "round": "Round of 16",
                },
                {
                    "espn_id": "k2", "league": "uefa.champions",
                    "date": "2027-03-16T20:00Z", "home_id": "1",
                    "home_name": "Team 1", "home_score": 1,
                    "away_id": "9", "away_name": "Team 9",
                    "away_score": 1, "state": "post", "round": "Round of 16",
                },
            ]
        )
        # 2-2 on aggregate: undecided (penalties not in the data).
        self.assertEqual(team_status(self.store, "9")[0], "active")
        self.assertEqual(team_status(self.store, "1")[0], "active")



    def test_tie_with_a_missing_score_is_undecided(self):
        # A finished leg with no score recorded counted as 0-0
        # and eliminated the team on a feed gap.
        from ucl.elimination import _tie_loser

        loser, _ = _tie_loser(
            [{"home_id": "1", "away_id": "2",
              "home_score": None, "away_score": 2},
             {"home_id": "2", "away_id": "1",
              "home_score": 0, "away_score": 0}], "1")
        self.assertIsNone(loser)


    def test_partial_table_is_not_a_finished_league_phase(self):
        # 25 rows all on 8 played, 11 teams missing: the team
        # ranked 25th was eliminated on a feed gap.
        self.store.upsert_teams(
            [{"espn_id": str(i), "name": "Team %d" % i,
              "abbreviation": "T%d" % i} for i in range(1, 26)],
            "uefa.champions")
        self.store.upsert_standings(
            # Level on points, so nobody is mathematically out;
            # only the rank-25 line could eliminate team 25.
            [_standing(str(i), i, 8, points=10)
             for i in range(1, 26)], "uefa.champions")
        self.assertFalse(league_phase_complete(self.store))
        self.assertEqual(team_status(self.store, "25")[0], "active")

    def test_duplicated_leg_does_not_decide_the_tie(self):
        _seed(self.store, played=8)
        leg = {
            "espn_id": "k1", "league": "uefa.champions",
            "date": "2027-03-10T20:00Z", "home_id": "1",
            "home_name": "Team 1", "home_score": 0,
            "away_id": "9", "away_name": "Team 9",
            "away_score": 1, "state": "post", "round": "Round of 16",
        }
        self.store.upsert_matches([leg, dict(leg)])
        self.assertEqual(team_status(self.store, "1")[0], "active")


    def test_one_leg_semi_final_is_not_a_decided_tie(self):
        # "final" as a substring decided one-leg semi-finals
        # and quarter-finals on aggregate.
        _seed(self.store, played=8)
        self.store.upsert_matches([{
            "espn_id": "s1", "league": "uefa.champions",
            "date": "2027-05-01T20:00Z", "home_id": "1",
            "home_name": "Team 1", "home_score": 0,
            "away_id": "9", "away_name": "Team 9",
            "away_score": 2, "state": "post", "round": "Semi-final",
        }])
        self.assertEqual(team_status(self.store, "1")[0], "active")

    def test_corrupt_rank_and_played_do_not_eliminate(self):
        # Rank 0 read as the round-of-16 zone and played=99
        # completed the league phase.
        from ucl.elimination import _number
        self.assertIsNone(_number(0, 1, 36))
        self.assertIsNone(_number(24.5, 1, 36))
        self.assertIsNone(_number(99, 0, 8))
        self.assertEqual(_number("8", 0, 8), 8)
        self.assertIsNone(_number("²", 0, 8))
        self.assertIsNone(_number("9" * 5000, 0, 8))

    def test_corrupt_tie_scores_are_undecided(self):
        from ucl.elimination import _tie_loser
        for bad in ("2", True, 1.5, -5, float("inf")):
            loser, _ = _tie_loser(
                [{"home_id": "1", "away_id": "2",
                  "home_score": bad, "away_score": 0},
                 {"home_id": "2", "away_id": "1",
                  "home_score": 0, "away_score": 0}], "1")
            self.assertIsNone(loser, bad)


class _FakeStore:
    def __init__(self, rows, matches=None):
        self.rows = rows
        self.matches = matches or []

    def standings(self, league):
        return self.rows

    def matches_for_team(self, team_id, league=None, since=None):
        return self.matches

    def season_start(self, league):
        return None


class TestTableIntegrity(unittest.TestCase):
    def _rows(self, played=8, points=10):
        return [{"espn_id": i, "rank": i, "played": played,
                 "points": points} for i in range(1, 37)]

    def test_duplicate_row_does_not_block_completion(self):
        rows = self._rows()
        rows.append({"espn_id": 25, "rank": 25, "played": 0,
                     "points": 0})
        store = _FakeStore(rows)
        self.assertTrue(league_phase_complete(store))
        self.assertEqual(team_status(store, 25)[0], "eliminated")

    def test_duplicated_rank_is_not_a_finished_table(self):
        rows = self._rows()
        rows[24]["rank"] = 24
        store = _FakeStore(rows)
        self.assertFalse(league_phase_complete(store))
        self.assertEqual(team_status(store, 25)[0], "active")

    def test_impossible_points_eliminate_nobody(self):
        # 24 points from 6 played is more than the maximum 18:
        # those totals eliminated the team behind them.
        rows = self._rows(played=6, points=24)
        rows[35] = {"espn_id": 36, "rank": 36, "played": 6,
                    "points": 0}
        self.assertEqual(
            team_status(_FakeStore(rows), 36)[0], "active")


    def test_tie_round_synonyms_and_implausible_scores(self):
        rows = self._rows()
        legs = [
            {"espn_id": "a", "round": "Knockout play-offs",
             "state": "POST", "home_id": 1, "away_id": 2,
             "home_score": 0, "away_score": 2, "date": "2027-02-01"},
            {"espn_id": "b", "round": "Play-offs", "state": "post",
             "home_id": 2, "away_id": 1, "home_score": 0,
             "away_score": 0, "date": "2027-02-08"},
        ]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0], "eliminated")
        legs[0]["away_score"] = 99
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0], "active")

    def test_round_spellings_group_legs_and_name_the_final(self):
        rows = self._rows()
        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-01"}
        # Hyphen on one leg, space on the other: one tie.
        legs = [leg("a", "Quarter Finals", 1, 2, 0, 1),
                leg("b", "Quarter-finals", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")
        # The final is one match however it is prefixed.
        legs = [leg("a", "UEFA Champions League Final",
                    1, 2, 0, 1)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")
        # UEFA calls the league phase the league stage; two
        # meetings there eliminate nobody.
        legs = [leg("a", "League Stage", 1, 2, 0, 1),
                leg("b", "league phase", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0], "active")

    def test_playoff_round_and_final_spellings(self):
        rows = self._rows()
        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-01"}
        legs = [leg("a", "Play-off Round", 1, 2, 0, 1),
                leg("b", "Knockout Play-offs", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")
        for name in ("Finals", "Grand Final", "UCL Final",
                     "European Cup Final"):
            legs = [leg("a", name, 1, 2, 0, 1)]
            self.assertEqual(
                team_status(_FakeStore(rows, legs), 1)[0],
                "eliminated", name)
        for name in ("League Phase Matchday 1", "Group Stage"):
            legs = [leg("a", name, 1, 2, 0, 1),
                    leg("b", name, 2, 1, 1, 0)]
            self.assertEqual(
                team_status(_FakeStore(rows, legs), 1)[0],
                "active", name)

    def test_leg_suffixes_and_short_round_names_group_ties(self):
        rows = self._rows()
        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-01"}
        # Leg suffixes split one tie into two one-leg ties.
        legs = [leg("a", "Semi-final 1st Leg", 1, 2, 0, 1),
                leg("b", "Semi-final Second Leg", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")
        legs = [leg("a", "Quarterfinal", 1, 2, 0, 1),
                leg("b", "Quarter-final Leg 2", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")
        legs = [leg("a", "R16", 1, 2, 0, 1),
                leg("b", "Round of Sixteen", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")
        # League meetings under ESPN's season name, or a
        # bare matchday, eliminate nobody.
        for name in ("Regular Season", "Matchday 3", "MD3"):
            legs = [leg("a", name, 1, 2, 0, 1),
                    leg("b", name, 2, 1, 1, 0)]
            self.assertEqual(
                team_status(_FakeStore(rows, legs), 1)[0],
                "active", name)


class TestLegPrefixRoundNames(unittest.TestCase):
    def test_leg_prefix_and_dated_final_group_ties(self):
        # "1st Leg Quarter-final" split the tie from its
        # second leg, and "Final 2027" read as two-legged,
        # so both losers stayed active.
        from ucl.elimination import _round_name

        self.assertEqual(_round_name("1st Leg Quarter-final"),
                         "quarter-final")
        self.assertEqual(_round_name("Leg 1: Quarter-final"),
                         "quarter-final")
        self.assertEqual(_round_name("Second Leg Semi-final"),
                         "semi-final")
        self.assertEqual(_round_name("Final 2027"), "final")
        self.assertEqual(_round_name("Grand Final 2027"), "final")


class TestPunctuatedRoundNames(unittest.TestCase):
    def test_punctuated_and_abbreviated_rounds_group_ties(self):
        from ucl.elimination import _round_name

        for name, expected in (
                ("Quarter-final, 1st leg", "quarter-final"),
                ("Quarter-final (1st leg)", "quarter-final"),
                ("Quarter-final \u2013 Leg 1", "quarter-final"),
                ("QF", "quarter-final"),
                ("SF", "semi-final"),
                ("Last 8", "quarter-final"),
                ("Last 4", "semi-final"),
                ("1/8 finals", "round of 16"),
                ("Eighth-finals", "round of 16"),
                ("1/4 finals", "quarter-final"),
                ("1/2 finals", "semi-final"),
                ("Playoff Round", "play-offs"),
                ("Champions League Final 2027", "final"),
                ("2027 Final", "final"),
                ("Final (2027)", "final"),
                ("League Phase, Matchday 1", "league phase"),
                # Singular beside plural, RO16 beside the
                # long name, and a year before the
                # competition name each split a tie (or
                # hid the final) from its other leg.
                ("Knockout play-off", "play-offs"),
                ("Knockout playoff", "play-offs"),
                ("Knockout play-offs", "play-offs"),
                ("RO16", "round of 16"),
                ("2027 UEFA Champions League Final", "final"),
                # A dated round beside its undated other leg
                # split the tie, a season range hid the
                # final, and a matchday written first counted
                # a league game as a knockout tie.
                ("Play-offs 2027", "play-offs"),
                ("Round of 16 2027", "round of 16"),
                ("Quarterfinals 2027", "quarter-final"),
                ("Semi-final 2026-27", "semi-final"),
                ("UEFA Champions League 2026-27 Final", "final"),
                ("Matchday 8 - League Phase", "league phase"),
                # The season written with a slash split the
                # tie the same way, and hid the final.
                ("2026/27 Final", "final"),
                ("Final 2026/27", "final"),
                ("Play-offs 2026/27", "play-offs"),
                ("2026/27 Play-offs", "play-offs"),
                ("Knockout Stage Play-offs", "play-offs")):
            self.assertEqual(_round_name(name), expected, name)

    def test_spelled_legs_article_and_sentence_punctuation(self):
        from ucl.elimination import _round_name

        # A leg number spelled out split the tie from its
        # other leg, "The Final"/"Final." read as two-legged
        # rounds, and "Round 16" split from "Round of 16":
        # every loser stayed active.
        for name, expected in (
                ("Leg one Quarter-final", "quarter-final"),
                ("Quarter-final leg two", "quarter-final"),
                ("Leg two Semi-final", "semi-final"),
                ("Semi-final leg one", "semi-final"),
                ("The Final", "final"),
                ("Final.", "final"),
                ("The Champions League Final", "final"),
                ("Round 16", "round of 16")):
            self.assertEqual(_round_name(name), expected, name)
        rows = [{"espn_id": i, "rank": i, "played": 8,
                 "points": 10} for i in range(1, 37)]

        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-01"}

        legs = [leg("a", "Leg one Quarter-final", 1, 2, 0, 1),
                leg("b", "Quarter-final leg two", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")
        for name in ("The Final", "Final."):
            legs = [leg("a", name, 1, 2, 0, 1)]
            self.assertEqual(
                team_status(_FakeStore(rows, legs), 1)[0],
                "eliminated", name)

    def test_leg_of_two_return_leg_group_phase_final_match(self):
        from ucl.elimination import _round_name

        # "Leg 1 of 2" / the "return leg" split a tie from
        # its other leg, "Last sixteen" split from "Round
        # of 16" and a "Final Match" read as two-legged, so
        # every loser stayed active; "Group Phase" counted
        # as knockout, so two league meetings eliminated
        # the loser.
        for name, expected in (
                ("Quarter-final leg 1 of 2", "quarter-final"),
                ("Leg 2 of 2 Semi-final", "semi-final"),
                ("Semi-final return leg", "semi-final"),
                ("Last sixteen", "round of 16"),
                ("Group Phase", "group stage"),
                ("Champions League Final Match", "final"),
                ("2027 Final Match", "final")):
            self.assertEqual(_round_name(name), expected, name)
        rows = [{"espn_id": i, "rank": i, "played": 8,
                 "points": 10} for i in range(1, 37)]

        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-01"}

        for legs, expected in (
                ([leg("a", "Quarter-final leg 1 of 2",
                      1, 2, 0, 1),
                  leg("b", "Quarter-final leg 2 of 2",
                      2, 1, 1, 0)], "eliminated"),
                ([leg("a", "Quarter-final first leg",
                      1, 2, 0, 1),
                  leg("b", "Quarter-final return leg",
                      2, 1, 1, 0)], "eliminated"),
                ([leg("a", "Group Phase", 1, 2, 0, 1),
                  leg("b", "Group Phase", 2, 1, 1, 0)],
                 "active"),
                ([leg("a", "Final Match", 1, 2, 0, 1)],
                 "eliminated")):
            self.assertEqual(
                team_status(_FakeStore(rows, legs), 1)[0],
                expected, legs)

    def test_tie_and_match_spellings_group_with_round(self):
        from ucl.elimination import _round_name

        # "Quarter-final tie" beside the plain round name
        # split the tie, the match/game leg spellings did
        # the same, and a "Group stage tie" counted as a
        # knockout round that eliminated the loser.
        for name, expected in (
                ("Quarter-final tie", "quarter-final"),
                ("Play-off tie", "play-offs"),
                ("Round of 16 tie", "round of 16"),
                ("Final tie", "final"),
                ("Quarter-final first match",
                 "quarter-final"),
                ("Semi-final match 2", "semi-final"),
                ("Semi-final return game", "semi-final"),
                ("Group stage tie", "group stage"),
                ("League phase tie", "league phase")):
            self.assertEqual(_round_name(name), expected, name)
        rows = [{"espn_id": i, "rank": i, "played": 8,
                 "points": 10} for i in range(1, 37)]

        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-01"}

        for legs, expected in (
                ([leg("a", "Quarter-final tie", 1, 2, 0, 1),
                  leg("b", "Quarter-final", 2, 1, 1, 0)],
                 "eliminated"),
                ([leg("a", "Quarter-final first match",
                      1, 2, 0, 1),
                  leg("b", "Quarter-final second match",
                      2, 1, 1, 0)], "eliminated"),
                ([leg("a", "Group stage tie", 1, 2, 0, 1),
                  leg("b", "Group stage tie", 2, 1, 1, 0)],
                 "active"),
                ([leg("a", "Final tie", 1, 2, 0, 1)],
                 "eliminated")):
            self.assertEqual(
                team_status(_FakeStore(rows, legs), 1)[0],
                expected, legs)

    def test_round_stage_and_fixture_spellings(self):
        from ucl.elimination import _round_name

        # A trailing round/stage word split the tie
        # ("Quarter-final round"), read the final as
        # two-legged ("Final round") and counted league
        # and group games as knockout rounds ("League
        # phase round"); the home/away legs, fixture
        # spellings and numbered ties split it too.
        for name, expected in (
                ("Quarter-final round", "quarter-final"),
                ("Quarter-final stage", "quarter-final"),
                ("Round of 16 round", "round of 16"),
                ("Final round", "final"),
                ("League phase round", "league phase"),
                ("Group stage round", "group stage"),
                ("Group", "group stage"),
                ("Group tie", "group stage"),
                ("Quarter-final home leg",
                 "quarter-final"),
                ("Quarter-final away leg",
                 "quarter-final"),
                ("Quarter-final second fixture",
                 "quarter-final"),
                ("Quarter-final fixture 2",
                 "quarter-final"),
                ("Quarter-final tie 1", "quarter-final"),
                ("Tie 2 Quarter-final", "quarter-final"),
                ("Knockout round", "knockout"),
                ("Knockout stage", "knockout")):
            self.assertEqual(_round_name(name), expected, name)
        rows = [{"espn_id": i, "rank": i, "played": 8,
                 "points": 10} for i in range(1, 37)]

        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-01"}

        for legs, expected in (
                ([leg("a", "Quarter-final round",
                      1, 2, 0, 1),
                  leg("b", "Quarter-final stage",
                      2, 1, 1, 0)], "eliminated"),
                ([leg("a", "Quarter-final home leg",
                      1, 2, 0, 1),
                  leg("b", "Quarter-final away leg",
                      2, 1, 1, 0)], "eliminated"),
                ([leg("a", "League phase round",
                      1, 2, 0, 1),
                  leg("b", "League phase round",
                      2, 1, 1, 0)], "active"),
                ([leg("a", "Group", 1, 2, 0, 1),
                  leg("b", "Group tie", 2, 1, 1, 0)],
                 "active"),
                ([leg("a", "Final round", 1, 2, 0, 1)],
                 "eliminated")):
            self.assertEqual(
                team_status(_FakeStore(rows, legs), 1)[0],
                expected, legs)

    def test_group_letters_and_numbered_legs(self):
        from ucl.elimination import _round_name

        # A group letter counted as a knockout round
        # ("Group A"), a spelled-out matchday did the
        # same ("League phase matchday one"), and a bare
        # leg number or tie letter split the tie
        # ("Quarter-final 1" beside "Quarter-final 2").
        for name, expected in (
                ("Group A", "group stage"),
                ("Group stage B", "group stage"),
                ("Group A matchday 1", "group stage"),
                ("League phase matchday one",
                 "league phase"),
                ("Matchday eight", "league phase"),
                ("Quarter-final 1", "quarter-final"),
                ("Quarter-final 2", "quarter-final"),
                ("Semi-final A", "semi-final"),
                ("Play-offs 1", "play-offs"),
                ("Round of 16 - 1", "round of 16")):
            self.assertEqual(_round_name(name), expected, name)
        rows = [{"espn_id": i, "rank": i, "played": 8,
                 "points": 10} for i in range(1, 37)]

        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-01"}

        for legs, expected in (
                ([leg("a", "Quarter-final 1", 1, 2, 0, 1),
                  leg("b", "Quarter-final 2", 2, 1, 1, 0)],
                 "eliminated"),
                ([leg("a", "Group A", 1, 2, 0, 1),
                  leg("b", "Group A", 2, 1, 1, 0)],
                 "active"),
                ([leg("a", "League phase matchday one",
                      1, 2, 0, 1),
                  leg("b", "League phase matchday two",
                      2, 1, 1, 0)], "active")):
            self.assertEqual(
                team_status(_FakeStore(rows, legs), 1)[0],
                expected, legs)

    def test_knockout_phase_play_offs_group_with_play_offs(self):
        from ucl.elimination import _round_name

        # UEFA's own name for the round split the tie
        # from a leg labelled plain play-offs, so the
        # loser stayed active.
        for name in ("Knockout phase play-offs",
                     "Knockout phase play-off",
                     "Knockout phase playoffs",
                     "UEFA Champions League knockout "
                     "phase play-offs"):
            self.assertEqual(_round_name(name), "play-offs",
                             name)
        rows = [{"espn_id": i, "rank": i, "played": 8,
                 "points": 10} for i in range(1, 37)]

        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-02-17"}

        legs = [leg("a", "Knockout phase play-offs",
                    1, 2, 0, 1),
                leg("b", "Play-offs", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")

    def test_final_venue_suffix_is_still_the_final(self):
        from ucl.elimination import _round_name

        # A venue suffix read as a two-legged round, so
        # the final loser stayed active: the separated,
        # parenthesised, at/in and bare stadium spellings
        # are all the one-match final. A replay tail is
        # not a venue and keeps its own name.
        for name in ("Final - Wembley",
                     "Final (Wembley Stadium)",
                     "Final [Budapest]",
                     "Final: Wembley Stadium",
                     "Final, Wembley",
                     "Final at Wembley",
                     "Final in Budapest",
                     "Final at the Wembley Stadium",
                     "Final Wembley Stadium",
                     "Champions League Final - Puskas Arena",
                     "UEFA Champions League Final 2027 "
                     "- Budapest",
                     "2027 Final - Budapest",
                     "Grand Final - Wembley",
                     "Finals - Wembley",
                     "Final Match - Wembley",
                     "Final (neutral venue)"):
            self.assertEqual(_round_name(name), "final", name)
        for name, expected in (
                ("Final - Replay", "final replay"),
                ("Final (Replay)", "final replay"),
                ("Cup Final", "cup final")):
            self.assertEqual(_round_name(name), expected, name)
        rows = [{"espn_id": i, "rank": i, "played": 8,
                 "points": 10} for i in range(1, 37)]
        legs = [{"espn_id": "a",
                 "round": "Final - Wembley Stadium",
                 "state": "post", "home_id": 1, "away_id": 2,
                 "home_score": 0, "away_score": 1,
                 "date": "2027-05-29"}]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")

    def test_venue_suffix_after_any_round(self):
        from ucl.elimination import _round_name

        # The venue suffix was only read after the final:
        # "Quarter-final - Emirates" split the tie from
        # its plain other leg so the loser stayed active,
        # and "League Phase - Wembley" counted as a
        # knockout round. The slash/pipe/at/bullet
        # separators and a year after the bracket hid the
        # final the same way. A replay, third-place or
        # play-off-final tail is not a venue.
        for name, expected in (
                ("Quarter-final - Emirates Stadium",
                 "quarter-final"),
                ("Quarter-final (Emirates)", "quarter-final"),
                ("Quarter-final 1st leg - Emirates",
                 "quarter-final"),
                ("Quarter-final Emirates Stadium",
                 "quarter-final"),
                ("Semi-final - Wembley", "semi-final"),
                ("Round of 16 - Bernabeu", "round of 16"),
                ("Play-offs - Wembley", "play-offs"),
                ("League Phase - Wembley", "league phase"),
                ("Group Stage - Wembley", "group stage"),
                ("Final / Wembley", "final"),
                ("Final | Wembley", "final"),
                ("Final @ Wembley", "final"),
                ("Final • Wembley", "final"),
                ("Final (Wembley) 2027", "final"),
                ("Play-offs - Final", "play offs final"),
                ("Final - Third place",
                 "final third place")):
            self.assertEqual(_round_name(name), expected,
                             name)
        rows = [{"espn_id": i, "rank": i, "played": 8,
                 "points": 10} for i in range(1, 37)]

        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-14"}

        legs = [leg("a", "Quarter-final - Emirates", 1, 2,
                    0, 1),
                leg("b", "Quarter-final", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")
        league = [leg("a", "League Phase - Wembley", 1, 2,
                      0, 1),
                  leg("b", "League Phase - Wembley", 2, 1,
                      1, 0)]
        self.assertNotEqual(
            team_status(_FakeStore(rows, league), 1)[0],
            "eliminated")


class TestYearPrefixRoundNames(unittest.TestCase):
    def test_year_before_any_round_groups_ties(self):
        from ucl.elimination import _round_name

        # Only the final read a leading year: "2027
        # Quarter-final" split its tie from the undated
        # leg so the loser stayed active, and "2027
        # League Phase" / "2027 Group Stage" counted as
        # knockout rounds that eliminated the loser of a
        # league or group game. A replay tail keeps its
        # own name.
        for name, expected in (
                ("2027 Quarter-final", "quarter-final"),
                ("2027 Semi-final", "semi-final"),
                ("2027 Round of 16", "round of 16"),
                ("2027 Play-offs", "play-offs"),
                ("2027 Knockout play-offs", "play-offs"),
                ("2027 League Phase", "league phase"),
                ("2027 Group Stage", "group stage"),
                ("2027 Group A", "group stage"),
                ("26/27 Quarter-final", "quarter-final"),
                ("2026/27 Quarter-final", "quarter-final"),
                ("2027 Final Replay", "final replay")):
            self.assertEqual(_round_name(name), expected,
                             name)
        rows = [{"espn_id": i, "rank": i, "played": 8,
                 "points": 10} for i in range(1, 37)]

        def leg(espn_id, round_name, home, away, hs, as_):
            return {"espn_id": espn_id, "round": round_name,
                    "state": "post", "home_id": home,
                    "away_id": away, "home_score": hs,
                    "away_score": as_, "date": "2027-04-14"}

        legs = [leg("a", "2027 Quarter-final", 1, 2, 0, 1),
                leg("b", "Quarter-final", 2, 1, 1, 0)]
        self.assertEqual(
            team_status(_FakeStore(rows, legs), 1)[0],
            "eliminated")
        league = [leg("a", "2027 League Phase", 1, 2,
                      0, 1),
                  leg("b", "2027 League Phase", 2, 1,
                      1, 0)]
        self.assertNotEqual(
            team_status(_FakeStore(rows, league), 1)[0],
            "eliminated")

    def test_eliminated_teams_includes_club_missing_from_table(self):
        # Team 9 lost its tie but has no standings row: it
        # read as eliminated on its own and was missing from
        # the set projections exclude by.
        class Store(_FakeStore):
            def teams(self, league=None):
                return [{"espn_id": "1"}, {"espn_id": "9"}]

        rows = [{"espn_id": "1", "rank": 1, "played": 8,
                 "points": 20}]
        legs = [
            {"espn_id": "a", "round": "Round of 16",
             "state": "post", "home_id": "9", "away_id": "1",
             "home_score": 0, "away_score": 2,
             "date": "2027-03-01"},
            {"espn_id": "b", "round": "Round of 16",
             "state": "post", "home_id": "1", "away_id": "9",
             "home_score": 1, "away_score": 0,
             "date": "2027-03-08"},
        ]
        store = Store(rows, legs)
        self.assertEqual(team_status(store, "9")[0], "eliminated")
        self.assertEqual(eliminated_teams(store), {"9"})


if __name__ == "__main__":
    unittest.main()
