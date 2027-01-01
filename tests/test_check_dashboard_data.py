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

if __name__ == "__main__":
    unittest.main()
