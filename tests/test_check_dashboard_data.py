"""Tests for the dashboard publish guard script."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_dashboard_data import check

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def _xi_players():
    positions = ["G"] + ["D"] * 4 + ["M"] * 3 + ["F"] * 3
    return [
        {"player": "Fit Player" if i == 10 else f"P{i}",
         "player_id": str(100 + i), "position": pos,
         "team": f"Club {i % 4}", "expected_points": 1.0}
        for i, pos in enumerate(positions)
    ]


def _payload(**overrides):
    payload = {
        "generated_at": (NOW - timedelta(hours=1)).isoformat(),
        "injuries_updated": (NOW - timedelta(hours=1)).isoformat(),
        "table": [{"team": f"Team {i}"} for i in range(36)],
        "players": [{"player": "Fit Player", "player_id": "1", "expected_points": 5.0}],
        "xi": {"formation": "4-3-3", "captain": "Fit Player",
               "players": _xi_players()},
        "ruled_out": [{"player": "Injured Player"}],
    }
    payload.update(overrides)
    return payload


class TestCheck(unittest.TestCase):
    def test_fresh_complete_payload_passes(self):
        problems, warnings = check(_payload(), now=NOW)
        self.assertEqual(problems, [])
        self.assertEqual(warnings, [])

    def test_non_finite_projection_fails(self):
        problems, _ = check(
            _payload(players=[{"player": "Fit Player",
                               "player_id": "1",
                               "expected_points": float("nan")}]),
            now=NOW)
        self.assertTrue(any("non-finite" in p for p in problems))

    def test_stale_generated_at_fails(self):
        problems, _ = check(
            _payload(
                generated_at=(NOW - timedelta(days=13)).isoformat()
            ),
            now=NOW,
        )
        self.assertTrue(any("generated_at" in p for p in problems))

    def test_empty_ruled_out_only_warns(self):
        # The cold-cache failure that froze the dashboard: fresh
        # ESPN data must still publish when no injury source
        # matched anybody.
        problems, warnings = check(
            _payload(ruled_out=[], injuries_updated=None), now=NOW
        )
        self.assertEqual(problems, [])
        self.assertEqual(len(warnings), 2)

    def test_ruled_out_player_in_pool_fails(self):
        problems, _ = check(
            _payload(ruled_out=[{"player": "Fit Player"}]), now=NOW
        )
        self.assertTrue(any("ruled out" in p for p in problems))

    def test_future_generated_at_fails(self):
        problems, _ = check(
            _payload(generated_at=(NOW + timedelta(days=2)).isoformat()),
            now=NOW,
        )
        self.assertTrue(any("future" in p for p in problems))

    def test_ruled_out_matched_by_id_not_name(self):
        # A different player who shares the ruled-out player's
        # name is not the ruled-out player.
        problems, _ = check(
            _payload(ruled_out=[{"player": "Fit Player",
                                 "player_id": "999"}]),
            now=NOW,
        )
        self.assertEqual(problems, [])
        problems, _ = check(
            _payload(ruled_out=[{"player": "Someone Else",
                                 "player_id": "1"}]),
            now=NOW,
        )
        self.assertTrue(any("ruled out" in p for p in problems))

    def test_xi_total_must_match_players_plus_captain(self):
        xi = {"formation": "4-3-3", "captain": "Fit Player",
              "total_points": 99.0,
              "players": [dict(p, expected_points=(
                  5.0 if p["player"] == "Fit Player" else 1.0))
                  for p in _xi_players()]}
        problems, _ = check(_payload(xi=xi), now=NOW)
        self.assertTrue(any("total" in p for p in problems))

    def test_xi_over_club_cap_fails(self):
        players = _xi_players()
        for slot in players[:4]:
            slot["team"] = "Same Club"
        xi = {"formation": "4-3-3", "captain": "Fit Player",
              "players": players}
        problems, _ = check(_payload(xi=xi), now=NOW)
        self.assertTrue(any("max 3 per club" in p for p in problems))

    def test_relaxed_xi_fails(self):
        xi = {"formation": "4-3-3", "captain": "Fit Player",
              "club_cap_relaxed": True, "players": _xi_players()}
        problems, _ = check(_payload(xi=xi), now=NOW)
        self.assertTrue(any("club_cap_relaxed" in p for p in problems))

    def test_xi_wrong_formation_counts_fail(self):
        players = _xi_players()
        players[1]["position"] = "F"
        xi = {"formation": "4-3-3", "captain": "Fit Player",
              "players": players}
        problems, _ = check(_payload(xi=xi), now=NOW)
        self.assertTrue(any("formation" in p for p in problems))

    def test_illegal_formation_xi_fails_even_if_headline_is_clean(self):
        bad = {"formation": "4-3-3", "captain": "Fit Player",
               "club_cap_relaxed": True, "players": _xi_players()}
        problems, _ = check(
            _payload(xi_by_formation={"4-3-3": bad}), now=NOW)
        self.assertTrue(any("4-3-3" in p for p in problems))

    def test_past_matchday_fails_however_fresh_the_export(self):
        problems, _ = check(
            _payload(matchday_dates={"dates": ["2026-12-09"]}), now=NOW)
        self.assertTrue(any("past matchday" in p for p in problems))

    def test_short_table_and_missing_xi_fail(self):
        problems, _ = check(
            _payload(table=[{"team": "Only"}], xi=None), now=NOW
        )
        self.assertEqual(len(problems), 2)


class TestCorruptSeededExport(unittest.TestCase):
    def test_non_object_and_corrupt_rows_fail_cleanly(self):
        problems, _ = check([], now=NOW)
        self.assertTrue(problems)
        problems, _ = check(_payload(
            players=["x"], xi="x", matchday_dates={"dates": [20260101]},
            watch=["x"], ruled_out=["x"],
            injury_health={"alerts": "dead"}), now=NOW)
        self.assertTrue(any("matchday" in p for p in problems))

    def test_same_team_36_times_is_not_a_table(self):
        problems, _ = check(
            _payload(table=[{"team": "Same"}] * 36), now=NOW)
        self.assertTrue(any("same team" in p for p in problems))

    def test_unknown_club_and_position_do_not_pass_the_cap(self):
        players = _xi_players()
        for slot in players:
            slot["team"] = "?"
            slot["position"] = None
        xi = {"formation": "4-3-3", "captain": "Fit Player",
              "players": players, "total_points": "12"}
        problems, _ = check(_payload(xi=xi), now=NOW)
        self.assertTrue(any("no club" in p for p in problems))
        self.assertTrue(any("positions" in p for p in problems))
        self.assertTrue(any("not a number" in p for p in problems))

    def test_infinite_max_age_does_not_wave_stale_data_through(self):
        problems, _ = check(
            _payload(generated_at="2020-01-01T00:00:00+00:00"),
            now=NOW, max_age_hours=float("inf"))
        self.assertTrue(any("max-age" in p for p in problems))
        self.assertTrue(any("more than 48h" in p for p in problems))

    def test_impossible_table_arithmetic_fails(self):
        # 36 distinct clubs, every one rank 1 with played 8,
        # no results and 99 points: passed size/name checks.
        table = [{"team": f"Team {i}", "rank": 1, "played": 8,
                  "wins": 0, "draws": 0, "losses": 0, "points": 99,
                  "goals_for": 0, "goals_against": 50,
                  "goal_difference": 50} for i in range(36)]
        problems, _ = check(_payload(table=table), now=NOW)
        self.assertTrue(any("ranks" in p for p in problems))
        self.assertTrue(any("does not add up" in p for p in problems))

    def test_all_negative_pool_and_unhashable_team_fail_cleanly(self):
        problems, _ = check(_payload(
            players=[{"player": "X", "player_id": "1",
                      "expected_points": -5.0}]), now=NOW)
        self.assertTrue(any("negative" in p for p in problems))
        table = [{"team": ["x"]}] + [
            {"team": f"Team {i}"} for i in range(35)]
        problems, _ = check(_payload(table=table), now=NOW)
        self.assertTrue(any("no usable name" in p for p in problems))

    def test_captain_outside_xi_with_a_total_does_not_crash(self):
        xi = {"formation": "4-3-3", "captain": "Ghost",
              "players": _xi_players(), "total_points": 12.0}
        problems, _ = check(_payload(xi=xi), now=NOW)
        self.assertTrue(any("captain is not in" in p for p in problems))

    def test_identity_spellings_do_not_bypass_the_guard(self):
        # Four from one club under four spellings, a table
        # listing one club twice under two spellings, pool
        # player_id "01" beside 1, and a ruled-out "01" whose
        # pool row is 1 all published: the guard keyed on the
        # raw spelling while the app keys on identity.
        players = _xi_players()
        for slot, team in zip(players, ("Arsenal", "arsenal ",
                                        "Arsenal FC", "ARSENAL")):
            slot["team"] = team
        xi = {"formation": "4-3-3", "captain": "Fit Player",
              "players": players}
        problems, _ = check(_payload(xi=xi), now=NOW)
        self.assertTrue(any("max 3 per club" in p for p in problems))

        table = [{"team": f"Team {i}"} for i in range(36)]
        table[35] = {"team": "team 0 "}
        problems, _ = check(_payload(table=table), now=NOW)
        self.assertTrue(any("same team" in p for p in problems))

        pool = [{"player": "A", "player_id": "01",
                 "expected_points": 5.0},
                {"player": "A Again", "player_id": 1,
                 "expected_points": 5.0}]
        problems, _ = check(_payload(players=pool), now=NOW)
        self.assertTrue(any("duplicate player_id" in p
                            for p in problems))

        problems, _ = check(_payload(
            ruled_out=[{"player": "Fit Player", "player_id": "01"}]),
            now=NOW)
        self.assertTrue(any("still in the pool" in p
                            for p in problems))

    def test_illegal_formation_shape_fails(self):
        # 2-3-5 and 3-6-1 match their own position counts, so
        # the counts check waved them through, though no
        # 5D/5M/3F squad can field either.
        for formation, positions in (
                ("2-3-5", ["G"] + ["D"] * 2 + ["M"] * 3 + ["F"] * 5),
                ("3-6-1", ["G"] + ["D"] * 3 + ["M"] * 6 + ["F"])):
            players = _xi_players()
            for slot, pos in zip(players, positions):
                slot["position"] = pos
            xi = {"formation": formation, "captain": "Fit Player",
                  "players": players}
            problems, _ = check(_payload(xi=xi), now=NOW)
            self.assertTrue(any("not a legal" in p
                                for p in problems), formation)

    def test_captain_flag_and_no_captain_total_are_checked(self):
        players = _xi_players()
        for slot in players:
            slot["captain"] = slot["player"] == "Fit Player"
        players[0]["captain"] = True
        xi = {"formation": "4-3-3", "captain": "Fit Player",
              "players": players, "total_points": 16.0,
              "total_points_no_captain": 999.0}
        problems, _ = check(_payload(xi=xi), now=NOW)
        self.assertTrue(any("captain flag" in p for p in problems))
        self.assertTrue(any("total_points_no_captain" in p
                            for p in problems))

    def test_ruled_out_player_in_xi_or_alternates_fails(self):
        # The pool was the only surface checked: a ruled-out
        # starter, or one offered as a swap alternate, passed.
        payload = _payload(
            players=[{"player": "Other", "player_id": "9",
                      "expected_points": 5.0}],
            ruled_out=[{"player": "Fit Player", "player_id": "110"}],
            alternates={"F": [{"player": "Fit Player",
                               "player_id": "110",
                               "expected_points": 9.0}]})
        problems, _ = check(payload, now=NOW)
        self.assertTrue(any("in the best XI" in p for p in problems))
        self.assertTrue(any("swap alternate" in p for p in problems))
        # A later matchday's XI may still carry him, flagged
        # as currently out rather than applied to that week.
        upcoming = {"label": "Matchday 9", "formations": {
            "4-3-3": {"formation": "4-3-3", "captain": "Fit Player",
                      "players": _xi_players()}}}
        payload = _payload(
            players=[{"player": "Other", "player_id": "9",
                      "expected_points": 5.0}],
            ruled_out=[{"player": "Fit Player", "player_id": "110"}],
            upcoming_xi=[upcoming])
        problems, _ = check(payload, now=NOW)
        # Once, for the headline XI; the upcoming copy of the
        # same XI must not add a second ruling-out problem.
        self.assertEqual(
            sum("ruled out" in p and "best XI" in p
                for p in problems), 1)

    def test_alternates_and_formation_key_are_checked(self):
        # Alternates were checked by neither gate: a striker
        # filed under "G" swapped into goal (the slot lends
        # him its position), a duplicate/NaN/no-club alternate
        # headed or bypassed the swap list, and an XI filed
        # under a formation key it does not match showed the
        # wrong shape under that tab.
        xi = {"formation": "4-3-3", "captain": "Fit Player",
              "players": _xi_players()}
        problems, _ = check(
            _payload(xi_by_formation={"3-5-2": xi}), now=NOW)
        self.assertTrue(any("does not match the formation" in p
                            for p in problems))
        for alternates in (
                {"G": [{"player": "Striker", "player_id": "999",
                        "position": "F", "team": "Club X",
                        "expected_points": 5.0}]},
                {"D": [{"player": "A", "player_id": "999",
                        "team": "Club X", "expected_points": 5.0},
                       {"player": "A again", "player_id": "0999",
                        "team": "Club Y", "expected_points": 4.0}]},
                {"D": [{"player": "A", "player_id": "999",
                        "team": "Club X",
                        "expected_points": float("nan")}]},
                {"D": [{"player": "A", "player_id": "999",
                        "expected_points": 5.0}]},
                {"Winger": [{"player": "A", "player_id": "999",
                             "team": "Club X",
                             "expected_points": 5.0}]}):
            problems, _ = check(
                _payload(alternates=alternates), now=NOW)
            self.assertTrue(
                any("alternates" in p for p in problems), alternates)

    def test_ruled_out_in_projections_or_watch_fails(self):
        # Projections/watch are presented as picks; a ruled-out
        # player there passed while the pool/XI/alternates
        # copies of the same export failed.
        for label in ("projections", "watch"):
            problems, _ = check(_payload(**{
                label: [{"player": "Injured Player",
                         "player_id": "999",
                         "expected_points": 5.0}],
                "ruled_out": [{"player": "Injured Player",
                               "player_id": "999"}]}), now=NOW)
            self.assertTrue(any(label in p and "ruled out" in p
                                for p in problems), label)
        problems, _ = check(_payload(projections=[
            {"player": "A", "player_id": "1",
             "expected_points": 5.0},
            {"player": "A", "player_id": "01",
             "expected_points": 5.0}]), now=NOW)
        self.assertTrue(any("same player twice" in p
                            for p in problems))


if __name__ == "__main__":
    unittest.main()
