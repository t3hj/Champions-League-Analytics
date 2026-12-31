"""Tests for the dashboard publish guard script."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_dashboard_data import check

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def _payload(**overrides):
    payload = {
        "generated_at": (NOW - timedelta(hours=1)).isoformat(),
        "injuries_updated": (NOW - timedelta(hours=1)).isoformat(),
        "table": [{"team": f"Team {i}"} for i in range(36)],
        "players": [{"player": "Fit Player", "player_id": "1", "expected_points": 5.0}],
        "xi": {"formation": "4-3-3", "captain": "Fit Player",
               "players": [{"player": "Fit Player"}] +
                          [{"player": f"P{i}"} for i in range(10)]},
        "ruled_out": [{"player": "Injured Player"}],
    }
    payload.update(overrides)
    return payload


class TestCheck(unittest.TestCase):
    def test_fresh_complete_payload_passes(self):
        problems, warnings = check(_payload(), now=NOW)
        self.assertEqual(problems, [])
        self.assertEqual(warnings, [])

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
              "players": [{"player": "Fit Player",
                           "expected_points": 5.0}] +
                         [{"player": f"P{i}", "expected_points": 1.0}
                          for i in range(10)]}
        problems, _ = check(_payload(xi=xi), now=NOW)
        self.assertTrue(any("total" in p for p in problems))

    def test_short_table_and_missing_xi_fail(self):
        problems, _ = check(
            _payload(table=[{"team": "Only"}], xi=None), now=NOW
        )
        self.assertEqual(len(problems), 2)


if __name__ == "__main__":
    unittest.main()
