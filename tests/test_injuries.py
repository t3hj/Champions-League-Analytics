"""Tests for injury mapping and refresh (offline, seeded cache,
mock API clients)."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.api_football import ApiFootballPlanError
from ucl.fotmob import FotMobError
from ucl.injuries import (
    match_player,
    probe_api_football_date,
    refresh_api_football_injuries,
    refresh_fotmob_injuries,
    refresh_fpl_injuries,
)
from ucl.store import Store

AF_INJURIES = [
    {
        "api_football_player_id": 276, "name": "Harry Kane",
        "type": "Injured", "injury_type": "Ankle Injury",
        "team_id": 157, "team_name": "Bayern Munich", "status": "OUT",
    },
    {
        "api_football_player_id": 277, "name": "Michael Olise",
        "type": "Doubtful", "injury_type": "Foot Injury",
        "team_id": 157, "team_name": "Bayern Munich", "status": "DOUBT",
    },
    {
        "api_football_player_id": 278, "name": "Alphonso Davies",
        "type": "Injured", "injury_type": "Hamstring Injury",
        "team_id": 157, "team_name": "Bayern Munich", "status": "OUT",
    },
    {
        # Not in the cache: must be reported, not guessed at.
        "api_football_player_id": 279, "name": "Nobody Here",
        "type": "Injured", "injury_type": "Knee Injury",
        "team_id": 157, "team_name": "Bayern Munich", "status": "OUT",
    },
]

FPL_INJURIES = [
    {
        "name": "Bukayo Saka", "web_name": "Saka", "team_name": "Arsenal",
        "status": "OUT", "injury_type": "Thigh injury",
        "return_date": "2026-12-20",
        "detail": "Thigh injury - Expected back 20 Dec",
    },
    {
        "name": "David Raya", "web_name": "Raya", "team_name": "Arsenal",
        "status": "DOUBT", "injury_type": "Shoulder injury",
        "return_date": None,
        "detail": "Shoulder injury - 75% chance of playing",
    },
]


def _seed(store):
    store.upsert_teams(
        [
            {"espn_id": "132", "name": "Bayern Munich", "abbreviation": "BAY"},
            {"espn_id": "359", "name": "Arsenal", "abbreviation": "ARS"},
            {"espn_id": "86", "name": "Real Madrid", "abbreviation": "RMA"},
        ],
        "uefa.champions",
    )
    store.upsert_players(
        [
            {"espn_id": "k1", "name": "Harry Kane", "position": "F",
             "position_name": "Forward", "team_id": "132", "jersey": 9,
             "age": 33},
            {"espn_id": "k2", "name": "Michael Olise", "position": "M",
             "position_name": "Midfielder", "team_id": "132", "jersey": 17,
             "age": 24},
            {"espn_id": "k3", "name": "Alphonso Davies", "position": "D",
             "position_name": "Defender", "team_id": "132", "jersey": 19,
             "age": 26},
            {"espn_id": "a1", "name": "Bukayo Saka", "position": "F",
             "position_name": "Forward", "team_id": "359", "jersey": 7,
             "age": 25},
            {"espn_id": "a2", "name": "David Raya", "position": "G",
             "position_name": "Goalkeeper", "team_id": "359", "jersey": 22,
             "age": 31},
            {"espn_id": "m1", "name": "Kylian Mbappé", "position": "F",
             "position_name": "Forward", "team_id": "86", "jersey": 10,
             "age": 27},
        ]
    )
    store.commit()


class TestMatchPlayer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = Store(self.tmp.name)
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_exact_name_and_team(self):
        self.assertEqual(
            match_player(self.store, "Harry Kane", "Bayern Munich"), "k1"
        )

    def test_accent_insensitive(self):
        self.assertEqual(
            match_player(self.store, "Kylian Mbappe", "Real Madrid"), "m1"
        )

    def test_web_name_last_name(self):
        self.assertEqual(
            match_player(
                self.store, "Bukayo Saka", "Arsenal", web_name="Saka"
            ),
            "a1",
        )

    def test_abbreviated_first_name_with_team(self):
        # API-Football lists players as e.g. "B. Saka": initial +
        # surname matches only on the confirmed team.
        self.assertEqual(
            match_player(self.store, "B. Saka", "Arsenal"), "a1"
        )
        self.assertEqual(
            match_player(self.store, "H. Kane", "Bayern Munich"), "k1"
        )

    def test_abbreviated_wrong_initial_is_none(self):
        self.assertIsNone(match_player(self.store, "X. Saka", "Arsenal"))

    def test_abbreviated_without_team_is_none(self):
        self.assertIsNone(match_player(self.store, "B. Saka", None))

    def test_unknown_player_is_none(self):
        self.assertIsNone(
            match_player(self.store, "Nobody Here", "Bayern Munich")
        )

    def test_unknown_team_falls_back_to_unique_name(self):
        self.assertEqual(
            match_player(self.store, "Harry Kane", "Some Other Club"), "k1"
        )

    def test_ambiguous_name_without_team_is_none(self):
        self.store.upsert_players(
            [
                {"espn_id": "x1", "name": "Alex Smith", "position": "M",
                 "position_name": "Midfielder", "team_id": "132",
                 "jersey": 1, "age": 20},
                {"espn_id": "x2", "name": "Alex Smith", "position": "M",
                 "position_name": "Midfielder", "team_id": "359",
                 "jersey": 2, "age": 21},
            ]
        )
        self.assertIsNone(match_player(self.store, "Alex Smith", None))

    def test_last_name_only_never_matches_wrong_player(self):
        # FPL web names are surnames: "Wright" (Haji Wright,
        # Coventry) must not match James Wright (Aston Villa),
        # and "Dominguez" (Nicolás Domínguez, Forest) must not
        # match Jorge Domínguez (Atlético Madrid).
        self.store.upsert_teams(
            [
                {"espn_id": "362", "name": "Aston Villa",
                 "abbreviation": "AVL"},
                {"espn_id": "1068", "name": "Atlético Madrid",
                 "abbreviation": "ATM"},
            ],
            "uefa.champions",
        )
        self.store.upsert_players(
            [
                {"espn_id": "w1", "name": "James Wright",
                 "position": "M", "position_name": "Midfielder",
                 "team_id": "362", "jersey": 1, "age": 20},
                {"espn_id": "d1", "name": "Jorge Domínguez",
                 "position": "M", "position_name": "Midfielder",
                 "team_id": "1068", "jersey": 1, "age": 20},
            ]
        )
        self.assertIsNone(
            match_player(
                self.store, "Haji Wright", "Coventry City",
                web_name="Wright",
            )
        )
        self.assertIsNone(
            match_player(
                self.store, "Nicolás Domínguez", "Nott'm Forest",
                web_name="Dominguez",
            )
        )

    def test_same_name_at_non_ucl_club_is_not_matched(self):
        # The cache holds players whose team reference points at
        # clubs outside the competition (stale transfers, cup
        # opponents). A name-only match to one of those would bench
        # the wrong player, so the fallback only considers UCL clubs.
        self.store.upsert_players(
            [
                {"espn_id": "x9", "name": "Rohan Ferguson",
                 "position": "M", "position_name": "Midfielder",
                 "team_id": "20039", "jersey": 1, "age": 20},
            ]
        )
        self.assertIsNone(
            match_player(self.store, "Rohan Ferguson", "Some PL Club")
        )


class TestRefreshApiFootball(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = Store(self.tmp.name)
        _seed(self.store)
        self.client = Mock()
        self.client.league_injuries.return_value = AF_INJURIES
        self.client.sidelined.return_value = "2027-02-20"

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_kane_davies_out_olise_doubt(self):
        summary = refresh_api_football_injuries(self.store, self.client)
        self.assertEqual(summary["matched"], 3)
        self.assertEqual(summary["out"], 2)
        self.assertEqual(summary["doubt"], 1)
        self.assertEqual(len(summary["unmatched"]), 1)
        self.assertEqual(summary["unmatched"][0]["name"], "Nobody Here")
        rows = {r["espn_id"]: r for r in
                self.store.conn.execute("SELECT * FROM injuries").fetchall()}
        self.assertEqual(rows["k1"]["status"], "OUT")
        self.assertEqual(rows["k1"]["injury_type"], "Ankle Injury")
        self.assertEqual(rows["k1"]["return_date"], "2027-02-20")
        self.assertIn("20 Feb 2027", rows["k1"]["detail"])
        self.assertEqual(rows["k2"]["status"], "DOUBT")
        self.assertEqual(rows["k3"]["status"], "OUT")
        # League coverage is set, so uninjured players are AVAILABLE.
        coverage = self.store.injury_coverage()
        self.assertIn("league:uefa.champions", coverage)
        self.assertEqual(
            coverage["league:uefa.champions"]["source"], "api-football"
        )

    def test_sidelined_failures_do_not_block(self):
        self.client.sidelined.side_effect = RuntimeError("boom")
        summary = refresh_api_football_injuries(self.store, self.client)
        self.assertEqual(summary["matched"], 3)
        rows = self.store.injuries_for_player("k1")
        self.assertIsNone(rows[0]["return_date"])

    def test_plan_error_propagates(self):
        self.client.league_injuries.side_effect = ApiFootballPlanError(
            "Free plans do not have access to this season"
        )
        with self.assertRaises(ApiFootballPlanError):
            refresh_api_football_injuries(self.store, self.client)
        # Nothing stored, no coverage claimed.
        self.assertEqual(self.store.injuries_for_player("k1"), [])
        self.assertEqual(self.store.injury_coverage(), {})


class TestRefreshFotmob(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = Store(self.tmp.name)
        _seed(self.store)
        self.client = Mock()
        self.client.league_teams.return_value = [
            {"fotmob_id": 9823, "name": "Bayern München"},
            {"fotmob_id": 9825, "name": "Arsenal"},
        ]
        self.client.unavailable.side_effect = lambda team_id: {
            9823: [
                {
                    "fotmob_player_id": 1156141, "name": "Jamal Musiala",
                    "injury_id": 69, "expected_return": "Early January 2027",
                    "type": "injury",
                },
                {
                    "fotmob_player_id": 194165, "name": "Harry Kane",
                    "injury_id": 30, "expected_return": "Late January 2027",
                    "type": "injury",
                },
                {
                    "fotmob_player_id": 1029063, "name": "Michael Olise",
                    "injury_id": 21, "expected_return": "About 1-2 weeks",
                    "type": "injury",
                },
                {
                    "fotmob_player_id": 751202,
                    "name": "Alphonso Davies",
                    "injury_id": 115, "expected_return": "Doubtful",
                    "type": "injury",
                },
                {
                    "fotmob_player_id": 385437, "name": "Serge Gnabry",
                    "injury_id": 42, "expected_return": "Back in training",
                    "type": "injury",
                },
            ],
            9825: [],
        }[team_id]
        self.client.player_data.side_effect = lambda player_id: {
            194165: {
                "injury_name": "Ankle injury",
                "expected_return": "Late January 2027",
                "last_updated": "2026-11-20",
            },
            1029063: {
                "injury_name": "Foot injury",
                "expected_return": "About 1-2 weeks",
                "last_updated": "2026-11-26",
            },
            751202: {
                "injury_name": "Hamstring injury",
                "expected_return": "Doubtful",
                "last_updated": "2026-11-21",
            },
        }.get(player_id) or {
            "injury_name": None, "expected_return": None,
            "last_updated": None,
        }

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_kane_davies_out_olise_doubt(self):
        summary = refresh_fotmob_injuries(self.store, self.client)
        # Musiala and Gnabry are not in the seeded cache: unmatched.
        self.assertEqual(summary["matched"], 3)
        self.assertEqual(summary["out"], 2)
        self.assertEqual(summary["doubt"], 1)
        self.assertEqual(len(summary["unmatched"]), 2)
        rows = {r["espn_id"]: r for r in
                self.store.conn.execute("SELECT * FROM injuries").fetchall()}
        self.assertEqual(rows["k1"]["status"], "OUT")
        self.assertEqual(rows["k1"]["injury_type"], "Ankle injury")
        # Fuzzy return text is stored verbatim, never as a date.
        self.assertIsNone(rows["k1"]["return_date"])
        self.assertIn("Late January 2027", rows["k1"]["detail"])
        self.assertIn("last updated 20 Nov 2026", rows["k1"]["detail"])
        self.assertEqual(rows["k2"]["status"], "OUT")
        self.assertIn("About 1-2 weeks", rows["k2"]["detail"])
        self.assertEqual(rows["k3"]["status"], "DOUBT")
        self.assertEqual(rows["k3"]["injury_type"], "Hamstring injury")
        # League coverage is set, so uninjured players are AVAILABLE.
        coverage = self.store.injury_coverage()
        self.assertIn("league:uefa.champions", coverage)
        self.assertEqual(
            coverage["league:uefa.champions"]["source"], "fotmob"
        )

    def test_one_club_failing_does_not_block_the_rest(self):
        self.client.unavailable.side_effect = lambda team_id: (
            (_ for _ in ()).throw(FotMobError("down"))
            if team_id == 9825
            else [
                {
                    "fotmob_player_id": 194165, "name": "Harry Kane",
                    "injury_id": 30, "expected_return": "Late January 2027",
                    "type": "injury",
                }
            ]
        )
        summary = refresh_fotmob_injuries(self.store, self.client)
        self.assertEqual(summary["matched"], 1)
        self.assertEqual(summary["failed_teams"], ["Arsenal"])

    def test_suspicious_empty_result_stores_nothing(self):
        self.client.unavailable.side_effect = None
        self.client.unavailable.return_value = []
        summary = refresh_fotmob_injuries(self.store, self.client)
        self.assertEqual(summary["matched"], 0)
        self.assertTrue(summary["suspicious_empty"])
        self.assertEqual(
            self.store.conn.execute("SELECT * FROM injuries").fetchall(), []
        )
        self.assertEqual(self.store.injury_coverage(), {})

    def test_player_data_failure_still_stores_the_row(self):
        self.client.player_data.side_effect = FotMobError("down")
        summary = refresh_fotmob_injuries(self.store, self.client)
        self.assertEqual(summary["matched"], 3)
        self.assertEqual(summary["enriched"], 0)
        rows = {r["espn_id"]: r for r in
                self.store.conn.execute("SELECT * FROM injuries").fetchall()}
        self.assertIn("Late January 2027", rows["k1"]["detail"])
        self.assertNotIn("last updated", rows["k1"]["detail"])

    def test_club_list_failure_propagates(self):
        self.client.league_teams.side_effect = FotMobError("down")
        with self.assertRaises(FotMobError):
            refresh_fotmob_injuries(self.store, self.client)
        self.assertEqual(
            self.store.conn.execute("SELECT * FROM injuries").fetchall(), []
        )


class TestProbeApiFootballDate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = Store(self.tmp.name)
        _seed(self.store)
        self.client = Mock()
        self.client.date_injuries.return_value = AF_INJURIES
        self.client.sidelined.return_value = "2027-02-20"

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_probe_ok_stores_without_enrichment(self):
        summary = probe_api_football_date(self.store, self.client, "2026-11-28")
        self.assertEqual(summary["probe"], "ok")
        self.assertEqual(summary["via"], "date-probe")
        self.assertEqual(summary["matched"], 3)
        self.assertEqual(summary["out"], 2)
        self.assertEqual(summary["doubt"], 1)
        # No /sidelined calls: the date probe does not enrich.
        self.client.sidelined.assert_not_called()
        rows = {r["espn_id"]: r for r in
                self.store.conn.execute("SELECT * FROM injuries").fetchall()}
        self.assertEqual(rows["k1"]["status"], "OUT")
        self.assertIsNone(rows["k1"]["return_date"])
        coverage = self.store.injury_coverage()
        self.assertEqual(
            coverage["league:uefa.champions"]["source"], "api-football"
        )
        self.assertEqual(
            self.store.get_meta("injuries_api_football_date_probe"), "ok"
        )

    def test_probe_plan_error_stores_nothing(self):
        self.client.date_injuries.side_effect = ApiFootballPlanError(
            "Free plans do not have access to this season"
        )
        summary = probe_api_football_date(self.store, self.client, "2026-11-28")
        self.assertEqual(summary["probe"], "plan_error")
        self.assertEqual(summary["matched"], 0)
        self.assertEqual(
            self.store.conn.execute("SELECT * FROM injuries").fetchall(), []
        )
        self.assertEqual(self.store.injury_coverage(), {})
        self.assertEqual(
            self.store.get_meta("injuries_api_football_date_probe"),
            "plan_error",
        )

    def test_probe_empty_stores_nothing(self):
        self.client.date_injuries.return_value = []
        summary = probe_api_football_date(self.store, self.client, "2026-11-28")
        self.assertEqual(summary["probe"], "empty")
        self.assertEqual(summary["matched"], 0)
        self.assertEqual(
            self.store.conn.execute("SELECT * FROM injuries").fetchall(), []
        )
        self.assertEqual(
            self.store.get_meta("injuries_api_football_date_probe"), "empty"
        )


class TestRefreshFpl(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = Store(self.tmp.name)
        _seed(self.store)
        self.client = Mock()
        self.client.injuries.return_value = FPL_INJURIES

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_saka_out_raya_doubt(self):
        summary = refresh_fpl_injuries(self.store, self.client)
        self.assertEqual(summary["matched"], 2)
        self.assertEqual(summary["out"], 1)
        self.assertEqual(summary["doubt"], 1)
        rows = self.store.injuries_for_player("a1")
        self.assertEqual(rows[0]["status"], "OUT")
        self.assertEqual(rows[0]["source"], "fpl")
        self.assertEqual(rows[0]["return_date"], "2026-12-20")
        # Only Arsenal gets coverage — Bayern and Real Madrid do not.
        coverage = self.store.injury_coverage()
        self.assertIn("team:359", coverage)
        self.assertNotIn("team:132", coverage)
        self.assertNotIn("league:uefa.champions", coverage)

    def test_matching_nobody_keeps_previous_rows(self):
        # Cold cache / moved names: FPL lists injured players but
        # none match. The previous rows must survive — storing the
        # empty result used to wipe them.
        refresh_fpl_injuries(self.store, self.client)
        self.client.injuries.return_value = [
            {"name": "Nobody Here", "web_name": "Here",
             "team_name": "Arsenal", "status": "OUT",
             "injury_type": "Knee injury", "return_date": None,
             "detail": "Knee injury"},
        ]
        summary = refresh_fpl_injuries(self.store, self.client)
        self.assertEqual(summary["matched"], 0)
        self.assertTrue(summary["kept_previous"])
        rows = self.store.injuries_for_player("a1")
        self.assertEqual(rows[0]["status"], "OUT")
        self.assertEqual(rows[0]["source"], "fpl")


if __name__ == "__main__":
    unittest.main()
