"""Tests for the dashboard export (offline, seeded cache)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from test_project import _seed
from ucl.export import ExportError, build_payload, export_payload
from ucl.store import Store


def _seed_xi(store):
    """Enough players across four clubs to fill a legal XI
    under the 3-per-club cap in every formation: the export
    gate now runs the publish guard's shared legality check,
    and the old two-club seed only produced a relaxed XI the
    guard always blocked."""
    store.upsert_teams(
        [{"espn_id": "900", "name": "Test Rovers",
          "abbreviation": "TRO"}], "uefa.champions")
    store.upsert_matches(
        [{"espn_id": "m4", "league": "uefa.champions",
          "date": "2026-12-09T20:00Z", "home_id": "148",
          "home_name": "PSV Eindhoven", "home_score": None,
          "away_id": "900", "away_name": "Test Rovers",
          "away_score": None, "state": "pre",
          "round": "League Phase"}])
    squad = [
        ("G", "86"), ("G", "148"),
        ("D", "86"), ("D", "86"), ("D", "83"), ("D", "83"),
        ("D", "148"), ("D", "148"), ("D", "900"),
        ("M", "86"), ("M", "83"), ("M", "148"), ("M", "148"),
        ("M", "900"), ("M", "900"), ("M", "900"),
        ("F", "86"), ("F", "83"), ("F", "148"), ("F", "900"),
    ]
    players = []
    for i, (pos, team_id) in enumerate(squad):
        players.append({
            "espn_id": "xi%d" % i, "name": "XI Player %d" % i,
            "position": pos,
            "position_name": {"G": "Goalkeeper", "D": "Defender",
                              "M": "Midfielder", "F": "Forward"}[pos],
            "team_id": team_id,
            "jersey": i + 1, "age": 25})
    store.upsert_players(players)
    for player in players:
        store.upsert_player_stats(player["espn_id"], {
            "goals": 1, "assists": 1, "shots": 5,
            "shots_on_target": 2, "appearances": 5,
            "minutes": 450, "starts": 5, "recoveries": 10,
            "clean_sheets": 1, "saves": 5,
            "yellow_cards": 0, "red_cards": 0})

class TestExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)
        from datetime import datetime, timezone
        self.store.set_meta(
            "last_refresh", datetime.now(timezone.utc).isoformat())

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_payload_shape(self):
        payload = build_payload(self.store)
        self.assertEqual(len(payload["table"]), 3)
        row = payload["table"][0]
        self.assertEqual(row["team"], "Real Madrid")
        self.assertEqual(row["points"], 15)
        self.assertEqual(row["status"], "R16")
        self.assertFalse(row["eliminated"])
        self.assertEqual(len(payload["watch"]), 2)
        self.assertEqual(payload["watch"][0]["player"], "Kylian Mbappé")
        self.assertGreater(payload["watch"][0]["expected_points"], 0)
        self.assertEqual(len(payload["projections"]), 2)
        self.assertIn("fixture", payload["projections"][0])

    def test_export_writes_file(self):
        _seed_xi(self.store)
        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "data.json"
            path, payload = export_payload(self.store, output)
            self.assertTrue(path.exists())
            loaded = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(loaded["table"][0]["team"], "Real Madrid")
            self.assertTrue(loaded["watch"])
            self.assertTrue(loaded["xi"])

    def test_stale_cache_refuses_to_export(self):
        self.store.set_meta("last_refresh", "2020-01-01T00:00:00Z")
        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "data.json"
            with self.assertRaises(ExportError):
                export_payload(self.store, output)
            self.assertFalse(output.exists())

    def test_broken_export_does_not_overwrite_good_data(self):
        _seed_xi(self.store)
        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "data.json"
            export_payload(self.store, output)
            good = output.read_text(encoding="utf-8")
            empty = Store(str(Path(tmpdir) / "empty.db"))
            try:
                with self.assertRaises(ExportError):
                    export_payload(empty, output)
            finally:
                empty.close()
            self.assertEqual(output.read_text(encoding="utf-8"), good)

    def test_projections_flag_doubt_players(self):
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "DOUBT",
              "detail": "Foot injury", "injury_type": "Foot injury"}],
            "uefa.champions",
            source="api-football",
        )
        payload = build_payload(self.store)
        self.assertEqual(
            payload["projections"][0]["injury_status"], "DOUBT"
        )
        self.assertEqual(payload["watch"][0]["injury_status"], "DOUBT")
        self.assertIsNone(payload["projections"][1]["injury_status"])

    def test_injuries_updated_and_ruled_out(self):
        self.store.set_meta(
            "last_injuries_refresh", "2026-11-29T00:17:06Z"
        )
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "OUT",
              "detail": "Ankle injury", "injury_type": "Ankle injury"}],
            "uefa.champions",
            source="api-football",
        )
        payload = build_payload(self.store)
        self.assertEqual(
            payload["injuries_updated"], "2026-11-29T00:17:06Z"
        )
        ruled = payload["ruled_out"]
        self.assertEqual(len(ruled), 1)
        self.assertEqual(ruled[0]["player"], "Kylian Mbappé")
        self.assertEqual(ruled[0]["position"], "F")
        self.assertEqual(ruled[0]["team"], "Real Madrid")
        self.assertIn("Ankle injury", ruled[0]["detail"])
        self.assertEqual(ruled[0]["source"], "api-football")
        # And he is absent from the pool — never present-and-null.
        names = [p["player"] for p in payload["players"]]
        self.assertNotIn("Kylian Mbappé", names)

    def test_ruled_out_ordered_by_relevance(self):
        # Two players out: the scorer (6 goals) must come before
        # the bench player (0 goals), not alphabetically.
        self.store.upsert_injuries(
            [
                {"athlete_id": "231388", "status": "OUT",
                 "detail": "Ankle injury", "injury_type": "Ankle injury"},
                {"athlete_id": "999", "status": "OUT",
                 "detail": "Knee injury", "injury_type": "Knee injury"},
            ],
            "uefa.champions",
            source="api-football",
        )
        payload = build_payload(self.store)
        ruled = payload["ruled_out"]
        self.assertEqual(len(ruled), 2)
        self.assertEqual(ruled[0]["player"], "Kylian Mbappé")
        self.assertEqual(ruled[1]["player"], "Bench Warmer")

    def test_suspended_player_is_ruled_out_with_a_reason(self):
        # rank_players excludes SUSPENDED too; the ruled-out list
        # used to carry OUT only, so he vanished unexplained.
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "SUSPENDED",
              "detail": "One-match ban", "injury_type": "Suspension"}],
            "uefa.champions",
            source="api-football",
        )
        payload = build_payload(self.store)
        ruled = payload["ruled_out"]
        self.assertEqual(len(ruled), 1)
        self.assertEqual(ruled[0]["status"], "SUSPENDED")
        self.assertNotIn(
            "Kylian Mbappé", [p["player"] for p in payload["players"]])

    def test_midfielder_clean_sheet_probability_is_exported(self):
        payload = build_payload(self.store)
        mids = [p for p in payload["players"] if p["position"] == "M"]
        self.assertTrue(mids)
        for mid in mids:
            self.assertIsInstance(mid["clean_sheet_prob"], float)

    def test_fixtures_and_matchday_dates(self):
        # The seeded matchday is a single fixture, Wed 9 Dec
        # 2026: calling it "tue" labelled every captain pick
        # with the wrong night.
        payload = build_payload(self.store)
        self.assertEqual(
            payload["matchday_dates"],
            {"tue": None, "wed": "2026-12-09", "dates": ["2026-12-09"]},
        )
        self.assertEqual(len(payload["fixtures"]), 3)
        real = payload["fixtures"]["Real Madrid"]
        self.assertEqual(len(real), 1)
        self.assertEqual(real[0]["opponent"], "Barcelona")
        self.assertEqual(real[0]["opponent_abbr"], "BAR")
        self.assertIn(real[0]["rating"], ("EASY", "MEDIUM", "HARD"))
        self.assertIsInstance(real[0]["score"], float)

    def test_player_enrichment(self):
        payload = build_payload(self.store)
        self.assertEqual(len(payload["players"]), 2)
        for player in payload["players"]:
            self.assertEqual(player["fixture_date"], "2026-12-09")
            self.assertIsInstance(player["fixture_rating"], float)
            self.assertIn("appearance", player["breakdown"])
            self.assertIn("goals", player["breakdown"])
            self.assertIn("assists", player["breakdown"])
            self.assertIn("clean sheet", player["breakdown"])
            self.assertEqual(
                set(player["discipline"]),
                {"yellows", "reds", "risk", "suspended", "ban_risk"},
            )
            self.assertFalse(player["discipline"]["suspended"])
        # Mbappe is a forward (no clean-sheet points), so no
        # clean-sheet probability column for him.
        mbappe = payload["players"][0]
        self.assertEqual(mbappe["player"], "Kylian Mbappé")
        self.assertIsNone(mbappe["clean_sheet_prob"])

    def test_projections_exclude_out_players(self):
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "OUT",
              "detail": "Ankle injury", "injury_type": "Ankle injury"}],
            "uefa.champions",
            source="api-football",
        )
        payload = build_payload(self.store)
        names = [p["player"] for p in payload["projections"]]
        self.assertNotIn("Kylian Mbappé", names)
        self.assertEqual(len(payload["watch"]), 1)


class TestExportXi(unittest.TestCase):
    """The XI payload needs a richer seed (enough players and two
    upcoming gameweeks), so it uses the XI test seed."""

    def setUp(self):
        from test_xi import _seed as xi_seed

        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        xi_seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_xi_payload(self):
        payload = build_payload(self.store)
        self.assertEqual(
            payload["formations"],
            ["3-4-3", "3-5-2", "4-2-3-1", "4-3-3", "4-4-2", "4-5-1",
             "5-2-3", "5-3-2", "5-4-1"],
        )
        self.assertFalse(payload["prices_available"])
        xi = payload["xi"]
        self.assertIsNotNone(xi)
        # Default XI is the highest-total formation.
        self.assertEqual(
            xi["total_points"],
            max(f["total_points"] for f in payload["xi_by_formation"].values()),
        )
        self.assertEqual(len(xi["players"]), 11)
        self.assertTrue(xi["captain"])
        self.assertGreater(xi["total_points"], xi["total_points_no_captain"])
        self.assertEqual(len(payload["xi_by_formation"]), 9)
        slot = xi["players"][0]
        self.assertIn("x", slot)
        self.assertIn("y", slot)
        self.assertIn("reason", slot)
        # Upcoming gameweeks: one more cluster in this seed.
        self.assertEqual(len(payload["upcoming_xi"]), 1)
        upcoming = payload["upcoming_xi"][0]
        self.assertEqual(len(upcoming["formations"]), 9)
        self.assertIn("F", upcoming["alternates"])
        self.assertGreaterEqual(len(payload["alternates"]["F"]), 5)

    def test_xi_captains_in_payload(self):
        payload = build_payload(self.store)
        caps = payload["xi"]["captains"]
        self.assertIsNotNone(caps["tue"])
        self.assertIsNotNone(caps["wed"])
        xi_names = [s["player"] for s in payload["xi"]["players"]]
        self.assertIn(caps["tue"]["player"], xi_names)
        self.assertIn(caps["wed"]["player"], xi_names)

    def test_matchday_dates_and_fixtures(self):
        payload = build_payload(self.store)
        self.assertEqual(
            payload["matchday_dates"],
            {"tue": "2026-12-08", "wed": "2026-12-09", "dates": ["2026-12-08", "2026-12-09"]},
        )
        self.assertEqual(len(payload["fixtures"]), 4)
        for fixtures in payload["fixtures"].values():
            self.assertEqual(len(fixtures), 2)
            for fx in fixtures:
                self.assertIn(fx["rating"], ("EASY", "MEDIUM", "HARD"))
                self.assertTrue(fx["opponent_abbr"])

    def test_player_clean_sheet_probability(self):
        payload = build_payload(self.store)
        keepers = [p for p in payload["players"] if p["position"] == "G"]
        self.assertGreater(len(keepers), 0)
        for keeper in keepers:
            self.assertIsInstance(keeper["clean_sheet_prob"], float)
            self.assertGreaterEqual(keeper["clean_sheet_prob"], 0)
            self.assertLessEqual(keeper["clean_sheet_prob"], 1)
            self.assertIn("clean sheet", keeper["breakdown"])
            # The red-card term is part of the projection; the
            # export filter used to drop it, so the dashboard
            # breakdown did not sum to the headline points.
            self.assertIn("red cards", keeper["breakdown"])
            # clean_sheet_prob is the team probability, which is
            # at least the minutes-weighted points term / 4.
            self.assertGreaterEqual(
                keeper["clean_sheet_prob"] + 0.01,
                keeper["breakdown"]["clean sheet"] / 4)

    def test_matchday_and_players_payload(self):
        payload = build_payload(self.store)
        # Current matchday comes from the fixture clusters.
        self.assertIsInstance(payload["matchday"], int)
        self.assertGreaterEqual(payload["matchday"], 1)
        self.assertTrue(payload["matchday_label"].startswith("Matchday"))
        # Player pool for the squad builder: sorted by expected
        # points, with the fields the dashboard needs, and no
        # prices anywhere (UEFA publishes none).
        players = payload["players"]
        self.assertGreater(len(players), 0)
        self.assertLessEqual(len(players), 500)
        points = [p["expected_points"] for p in players]
        self.assertEqual(points, sorted(points, reverse=True))
        for player in players:
            self.assertIn("player", player)
            self.assertIn(player["position"], ("G", "D", "M", "F"))
            self.assertIn("team", player)
            self.assertIn("fixture", player)
            self.assertIn("injury_status", player)
            self.assertNotIn("price", player)

    def test_corrupt_predecessor_shape_does_not_crash_or_vouch(self):
        from datetime import datetime, timezone

        from ucl.export import _payload_problems

        now = datetime.now(timezone.utc).isoformat()
        payload = {"table": [{"team": "A"}],
                   "players": [{"player_id": "1"}],
                   "xi": {"formation": "4-3-3",
                          "captain": "P10",
                          "players": [
                              {"player": "P%d" % i,
                               "player_id": str(i),
                               "position": pos,
                               "team": "Club %d" % (i % 4)}
                              for i, pos in enumerate(
                                  ["G"] + ["D"] * 4
                                  + ["M"] * 3 + ["F"] * 3)]},
                   "generated_at": now}
        # A list predecessor crashed .get; a string "table"
        # counted its characters as teams in the shrink check.
        self.assertEqual(_payload_problems(payload, ["x"]), [])
        self.assertEqual(
            _payload_problems(
                payload,
                {"table": "x" * 36, "players": "y" * 99,
                 "generated_at": now}),
            [])
        duplicated = {"table": [{"team": "A"}, {"team": "A"}],
                      "players": [{"player_id": "1"},
                                  {"player_id": "1"}],
                      "generated_at": now}
        problems = _payload_problems(duplicated, None)
        self.assertTrue(any("same team" in p for p in problems))
        self.assertTrue(any("same player" in p for p in problems))
        # Respelled identities are the same team/player, and
        # an XI shell is not a headline XI.
        respelled = {"table": [{"team": "Arsenal"},
                               {"team": "arsenal "}],
                     "players": [{"player_id": "01"},
                                 {"player_id": 1},
                                 {"player_id": 0},
                                 {"player_id": "0"}],
                     "xi": {"players": [], "captain": "Nobody"},
                     "generated_at": now}
        problems = _payload_problems(respelled, None)
        self.assertTrue(any("same team" in p for p in problems))
        self.assertTrue(any("same player" in p for p in problems))
        self.assertTrue(any("expected 11" in p for p in problems))


    def test_no_xi_never_publishes_even_without_a_predecessor(self):
        from datetime import datetime, timezone

        from ucl.export import _payload_problems

        now = datetime.now(timezone.utc).isoformat()
        payload = {"table": [{"team": "A"}],
                   "players": [{"player_id": "1"}],
                   "generated_at": now}
        for existing in (None, ["corrupt"]):
            problems = _payload_problems(payload, existing)
            self.assertIn("best XI is missing", problems)

    def test_illegal_xi_and_alternates_refuse_at_export(self):
        # The export gate was weaker than the publish guard:
        # a blank captain, illegal formation, four from one
        # club and a striker alternate under "G" all passed
        # here and only failed after the file was replaced.
        from datetime import datetime, timezone

        from ucl.export import _payload_problems

        now = datetime.now(timezone.utc).isoformat()
        positions = ["G"] + ["D"] * 4 + ["M"] * 3 + ["F"] * 3
        players = [
            {"player": "P%d" % i, "player_id": str(i),
             "position": pos,
             "team": "Same Club" if i < 4 else "Club %d" % i}
            for i, pos in enumerate(positions)]
        payload = {
            "table": [{"team": "T%d" % i} for i in range(36)],
            "players": [{"player_id": "1"}],
            "generated_at": now,
            "xi": {"formation": "2-3-5", "captain": "",
                   "players": players},
            "alternates": {"G": [{
                "player": "Striker", "player_id": "999",
                "position": "F", "team": "Club X",
                "expected_points": 5.0}]},
        }
        problems = _payload_problems(payload, None)
        self.assertTrue(any("captain is not in" in p
                            for p in problems))
        self.assertTrue(any("max 3 per club" in p
                            for p in problems))
        self.assertTrue(any("not a legal" in p for p in problems))
        self.assertTrue(any("alternates" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
