"""Tests for the CLI report builders (offline, in-memory cache)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.cli import (
    _fetch_many,
    _refresh_injuries,
    build_parser,
    cmd_refresh,
    cmd_refresh_injuries,
    format_fixtures,
    format_player_report,
    format_team_report,
    resolve_team,
)
from ucl.store import Store


def _seed(store):
    store.upsert_teams(
        [
            {"espn_id": "86", "name": "Real Madrid", "abbreviation": "RMA"},
            {"espn_id": "148", "name": "PSV Eindhoven", "abbreviation": "PSV"},
        ],
        "uefa.champions",
    )
    store.upsert_standings(
        [
            {
                "espn_id": "86",
                "rank": 1,
                "played": 5,
                "wins": 5,
                "draws": 0,
                "losses": 0,
                "goals_for": 18,
                "goals_against": 8,
                "goal_difference": 10,
                "points": 15,
            }
        ],
        "uefa.champions",
    )
    store.upsert_matches(
        [
            {
                "espn_id": "1",
                "league": "uefa.champions",
                "date": "2026-11-24T20:00Z",
                "home_id": "86",
                "home_name": "Real Madrid",
                "home_score": 5,
                "away_id": "148",
                "away_name": "PSV Eindhoven",
                "away_score": 1,
                "state": "post",
                "round": "League Phase",
            },
            {
                "espn_id": "2",
                "league": "uefa.champions",
                "date": "2026-11-04T20:00Z",
                "home_id": "887",
                "home_name": "AEK Athens",
                "home_score": 2,
                "away_id": "86",
                "away_name": "Real Madrid",
                "away_score": 3,
                "state": "post",
                "round": "League Phase",
            },
            {
                "espn_id": "3",
                "league": "uefa.champions",
                "date": "2027-01-27T20:00Z",
                "home_id": "86",
                "home_name": "Real Madrid",
                "home_score": None,
                "away_id": "110",
                "away_name": "Internazionale",
                "away_score": None,
                "state": "pre",
                "round": "League Phase",
            },
        ]
    )


class TestTeamReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_resolve_team_by_name_and_abbreviation(self):
        self.assertEqual(resolve_team(self.store, "Real Madrid")["espn_id"], "86")
        self.assertEqual(resolve_team(self.store, "rma")["espn_id"], "86")
        self.assertEqual(resolve_team(self.store, "PSV")["espn_id"], "148")

    def test_resolve_team_not_found(self):
        with self.assertRaises(LookupError):
            resolve_team(self.store, "Zanzibar")

    def test_team_report_contents(self):
        report = format_team_report(self.store, "Real Madrid")
        self.assertIn("Real Madrid (RMA)", report)
        self.assertIn("#1", report)
        self.assertIn("15 pts", report)
        self.assertIn("UCL form (last 5): WW", report)
        self.assertIn("Real Madrid 5-1 PSV Eindhoven", report)
        self.assertIn("Internazionale", report)  # upcoming fixture

    def test_team_report_shows_domestic_form(self):
        self.store.upsert_teams(
            [{"espn_id": "86", "name": "Real Madrid", "abbreviation": "RMA"}],
            "esp.1",
        )
        self.store.upsert_standings(
            [
                {
                    "espn_id": "86",
                    "rank": 2,
                    "played": 14,
                    "wins": 10,
                    "draws": 2,
                    "losses": 2,
                    "goals_for": 30,
                    "goals_against": 12,
                    "goal_difference": 18,
                    "points": 32,
                }
            ],
            "esp.1",
        )
        self.store.upsert_matches(
            [
                {
                    "espn_id": "d1",
                    "league": "esp.1",
                    "date": "2026-11-22T20:00Z",
                    "home_id": "86",
                    "home_name": "Real Madrid",
                    "home_score": 3,
                    "away_id": "90",
                    "away_name": "Sevilla",
                    "away_score": 0,
                    "state": "post",
                    "round": "Regular Season",
                }
            ]
        )
        report = format_team_report(self.store, "Real Madrid")
        self.assertIn("La Liga: #2 — 32 pts (10W 2D 2L), form W", report)

    def test_fixtures_lists_upcoming_only(self):
        listing = format_fixtures(self.store)
        self.assertIn("Internazionale", listing)
        self.assertNotIn("PSV Eindhoven", listing)

    def test_fixtures_for_team(self):
        listing = format_fixtures(self.store, team="Real Madrid")
        self.assertIn("Upcoming fixtures — Real Madrid", listing)
        self.assertIn("Internazionale", listing)

    def test_fixtures_for_team_with_none(self):
        listing = format_fixtures(self.store, team="PSV")
        self.assertIn("(none scheduled)", listing)

    def test_undated_fixture_sorts_last_and_limit_is_honest(self):
        self.store.upsert_matches([
            {"espn_id": "u0", "league": "uefa.champions",
             "date": None, "home_id": "86",
             "home_name": "Real Madrid", "home_score": None,
             "away_id": "148", "away_name": "PSV Eindhoven",
             "away_score": None, "state": "pre"},
        ])
        listing = format_fixtures(self.store, team="Real Madrid")
        lines = [l for l in listing.splitlines() if "PSV" in l
                 or "Internazionale" in l]
        self.assertIn("Internazionale", lines[0])
        self.assertTrue(lines[-1].strip().startswith("?"))
        # limit=-1 used to drop the last fixture silently and
        # limit=0 printed a bare title over scheduled fixtures.
        self.assertIn("no fixtures shown",
                      format_fixtures(self.store, team="Real Madrid",
                                      limit=-1))
        self.assertIn("no fixtures shown",
                      format_fixtures(self.store, team="Real Madrid",
                                      limit=0))


class TestPlayerReport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)
        self.store.upsert_players(
            [
                {
                    "espn_id": "231388",
                    "name": "Kylian Mbappé",
                    "position": "F",
                    "position_name": "Forward",
                    "team_id": "86",
                    "jersey": 9,
                    "age": 27,
                }
            ]
        )
        self.store.upsert_player_stats(
            "231388",
            {
                "goals": 5,
                "assists": 2,
                "shots": 18,
                "shots_on_target": 11,
                "appearances": 5,
                "minutes": 450,
                "starts": 5,
                "yellow_cards": 1,
                "red_cards": 0,
                "recoveries": 3,
                "big_chances_created": 4,
            },
        )
        self.store.record_player_event("231388", "1", "2026-11-24T20:00Z", "goal")
        self.store.record_player_event("231388", "2", "2026-11-04T20:00Z", "assist")
        self.store.commit()

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_player_report_contents(self):
        report = format_player_report(self.store, "Mbappé")
        self.assertIn("Kylian Mbappé — Forward · Real Madrid", report)
        self.assertIn("5 apps (5 starts), 450 mins", report)
        self.assertIn("5 goals, 2 assists", report)
        self.assertIn("Per 90: 1.00 goals, 0.40 assists", report)
        self.assertIn("goal vs PSV Eindhoven", report)
        self.assertIn("assist vs AEK Athens", report)

    def test_fractional_counts_are_unknown_not_truncated(self):
        self.store.upsert_player_stats(
            "231388",
            {"goals": 2.9, "assists": 1, "shots": 5,
             "shots_on_target": 2, "appearances": 3.7,
             "minutes": 270, "starts": 3, "yellow_cards": 0,
             "red_cards": 0, "recoveries": 1,
             "big_chances_created": 1},
        )
        report = format_player_report(self.store, "Mbappé")
        self.assertIn("? apps", report)
        self.assertIn("? goals", report)
        self.assertNotIn("Per 90", report)

    def test_player_not_found(self):
        from ucl.cli import resolve_player

        with self.assertRaises(LookupError):
            resolve_player(self.store, "Zanzibar")


class TestHeadToHead(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_h2h_report(self):
        from ucl.cli import format_h2h

        report = format_h2h(self.store, "Real Madrid", "PSV")
        self.assertIn("Real Madrid vs PSV Eindhoven — head to head", report)
        self.assertIn("1 meetings: Real Madrid 1W, 0D, PSV Eindhoven 0W (goals 5-1)", report)
        self.assertIn("Real Madrid 5-1 PSV Eindhoven", report)

    def test_h2h_goals_are_by_club_id_not_name(self):
        from ucl.cli import format_h2h

        # An old cache row under a former name: name matching
        # scored each club the other side's goals (1-1 for 4-1).
        self.store.upsert_matches([
            {"espn_id": "h9", "league": "uefa.champions",
             "date": "2020-01-01T20:00Z", "home_id": "86",
             "home_name": "Real Madrid CF", "home_score": 4,
             "away_id": "148", "away_name": "PSV Eindhoven",
             "away_score": 1, "state": "post"},
        ])
        report = format_h2h(self.store, "Real Madrid", "PSV")
        self.assertIn("(goals 9-2)", report)

    def test_h2h_no_meetings(self):
        from ucl.cli import format_h2h

        report = format_h2h(self.store, "Real Madrid", "Real Madrid")
        self.assertIn("No past meetings", report)


class TestProjectFormat(unittest.TestCase):
    """format_project / format_watch doubt markers (project seed)."""

    def setUp(self):
        from test_project import _seed as project_seed

        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        project_seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_doubt_marker_in_project_and_watch(self):
        from ucl.cli import format_project, format_watch

        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "DOUBT",
              "detail": "Foot injury", "injury_type": "Foot injury"}],
            "uefa.champions",
            source="api-football",
        )
        self.assertIn("[DOUBT]", format_project(self.store, limit=10))
        self.assertIn("[DOUBT]", format_watch(self.store, limit=10))

    def test_no_marker_without_injury(self):
        from ucl.cli import format_project, format_watch

        self.assertNotIn("[DOUBT]", format_project(self.store, limit=10))
        self.assertNotIn("[DOUBT]", format_watch(self.store, limit=10))


class TestRefreshInjuriesCommand(unittest.TestCase):
    """The injuries refresh wires API-Football (probe), FotMob and
    FPL together and never calls ESPN's injury endpoints (they
    return empty lists). Clients are mocked; the refresh functions
    themselves run for real."""

    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.store = Store(self.tmp.name)
        from test_injuries import _seed as injuries_seed

        injuries_seed(self.store)

        fotmob = Mock()
        fotmob.league_teams.return_value = [
            {"fotmob_id": 9823, "name": "Bayern München"},
            {"fotmob_id": 9825, "name": "Arsenal"},
        ]
        fotmob.unavailable.side_effect = lambda team_id: {
            9823: [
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
            ],
            9825: [],
        }[team_id]
        fotmob.player_data.side_effect = lambda player_id: {
            194165: {
                "injury_name": "Ankle injury",
                "expected_return": "Late January 2027",
                "last_updated": "2026-11-20",
            },
        }.get(player_id) or {
            "injury_name": None, "expected_return": None,
            "last_updated": None,
        }
        self.fotmob = fotmob

        from test_injuries import FPL_INJURIES

        fpl = Mock()
        fpl.injuries.return_value = FPL_INJURIES
        self.fpl = fpl

        from test_injuries import AF_INJURIES

        self.af_injuries = AF_INJURIES

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def _patches(self, af_client):
        return (
            patch("ucl.api_football.ApiFootballClient",
                  return_value=af_client),
            patch("ucl.fotmob.FotMobClient", return_value=self.fotmob),
            patch("ucl.fpl.FplClient", return_value=self.fpl),
        )

    def _run(self, af_client):
        af_patch, fotmob_patch, fpl_patch = self._patches(af_client)
        with af_patch, fotmob_patch, fpl_patch:
            _refresh_injuries(self.store)

    def test_no_key_and_fotmob_opted_in_runs_fotmob_and_fpl(self):
        af_client = Mock()
        with patch.dict(os.environ, {"UCL_ENABLE_FOTMOB": "1"}):
            os.environ.pop("API_FOOTBALL_KEY", None)
            self._run(af_client)
        af_client.date_injuries.assert_not_called()
        kane = self.store.injuries_for_player("k1")[0]
        self.assertEqual(kane["source"], "fotmob")
        self.assertEqual(kane["status"], "OUT")
        davies = self.store.injuries_for_player("k3")[0]
        self.assertEqual(davies["status"], "DOUBT")
        saka = self.store.injuries_for_player("a1")[0]
        self.assertEqual(saka["source"], "fpl")
        self.assertEqual(saka["status"], "OUT")
        self.assertEqual(saka["return_date"], "2026-12-20")
        coverage = self.store.injury_coverage()
        self.assertEqual(
            coverage["league:uefa.champions"]["source"], "fotmob"
        )
        self.assertEqual(coverage["team:359"]["source"], "fpl")

    def test_probe_ok_skips_fotmob_and_fpl(self):
        af_client = Mock()
        af_client.date_injuries.return_value = self.af_injuries
        with patch.dict(os.environ, {"API_FOOTBALL_KEY": "test-key"}):
            self._run(af_client)
        self.fotmob.league_teams.assert_not_called()
        self.fpl.injuries.assert_not_called()
        kane = self.store.injuries_for_player("k1")[0]
        self.assertEqual(kane["source"], "api-football")
        self.assertEqual(kane["status"], "OUT")
        self.assertEqual(
            self.store.get_meta("injuries_api_football_date_probe"), "ok"
        )

    def test_probe_plan_error_falls_through_to_fotmob_and_fpl(self):
        from ucl.api_football import ApiFootballPlanError

        af_client = Mock()
        af_client.date_injuries.side_effect = ApiFootballPlanError(
            "Free plans do not have access to this season"
        )
        af_client.league_injuries.side_effect = ApiFootballPlanError(
            "Free plans do not have access to this season"
        )
        with patch.dict(os.environ, {"API_FOOTBALL_KEY": "test-key",
                                     "UCL_ENABLE_FOTMOB": "1"}):
            self._run(af_client)
        self.assertEqual(
            self.store.get_meta("injuries_api_football_date_probe"),
            "plan_error",
        )
        kane = self.store.injuries_for_player("k1")[0]
        self.assertEqual(kane["source"], "fotmob")
        self.assertEqual(kane["status"], "OUT")
        saka = self.store.injuries_for_player("a1")[0]
        self.assertEqual(saka["source"], "fpl")

    def test_fotmob_down_still_runs_fpl_and_never_crashes(self):
        from ucl.fotmob import FotMobError

        self.fotmob.league_teams.side_effect = FotMobError("down")
        af_client = Mock()
        with patch.dict(os.environ, {"UCL_ENABLE_FOTMOB": "1"}):
            os.environ.pop("API_FOOTBALL_KEY", None)
            self._run(af_client)
        saka = self.store.injuries_for_player("a1")[0]
        self.assertEqual(saka["source"], "fpl")
        self.assertEqual(saka["status"], "OUT")
        # No league coverage: uninjured players are NO DATA, not
        # AVAILABLE.
        self.assertNotIn(
            "league:uefa.champions", self.store.injury_coverage()
        )

    def test_fotmob_is_off_by_default(self):
        # FotMob's terms ban automated retrieval; respecting its
        # bot block is not permission. Without the explicit
        # opt-in the client is never even called, and non-PL
        # availability stays unknown rather than scraped.
        af_client = Mock()
        with patch.dict(os.environ):
            os.environ.pop("API_FOOTBALL_KEY", None)
            os.environ.pop("UCL_ENABLE_FOTMOB", None)
            self._run(af_client)
        self.fotmob.league_teams.assert_not_called()
        saka = self.store.injuries_for_player("a1")[0]
        self.assertEqual(saka["source"], "fpl")
        self.assertNotIn(
            "league:uefa.champions", self.store.injury_coverage()
        )

    def test_refresh_injuries_command_is_registered(self):
        args = build_parser().parse_args(["refresh-injuries"])
        self.assertIs(args.func, cmd_refresh_injuries)

    def test_full_refresh_stamps_last_injuries_refresh(self):
        """The full refresh refreshes injuries too, so it stamps
        last_injuries_refresh. The export and the workflow guard
        read that timestamp; without it a full refresh from a cold
        cache publishes an export with no injury timestamp and the
        guard refuses it (3 Dec 2026: the refresh job failed at the
        guard for exactly this reason)."""
        from datetime import datetime, timezone

        probe = Store(self.tmp.name + ".probe")
        args = Mock()
        args.full = True
        order = []
        try:
            with (
                patch("ucl.cli.EspnClient", return_value=Mock()),
                patch("ucl.cli.Store", return_value=probe),
                patch("ucl.cli._refresh_league", return_value=([], [], [], True)),
                patch("ucl.cli._refresh_domestic", return_value={}),
                patch("ucl.cli._refresh_cups", return_value={}),
                patch(
                    "ucl.cli._refresh_players",
                    side_effect=lambda *a: order.append("players"),
                ),
                patch(
                    "ucl.cli._refresh_injuries",
                    side_effect=lambda store: (
                        order.append("injuries") or True
                    ),
                ) as refresh_injuries,
            ):
                self.assertEqual(cmd_refresh(args), 0)
            refresh_injuries.assert_called_once_with(probe)
            # Players first: injury records match onto cached
            # players, so a cold cache must fetch players before
            # injuries or nobody matches and nothing is stored.
            self.assertEqual(order, ["players", "injuries"])
            check = Store(self.tmp.name + ".probe")
            try:
                stamped = check.get_meta("last_injuries_refresh")
            finally:
                check.close()
            self.assertTrue(stamped)
            age = datetime.now(timezone.utc) - datetime.fromisoformat(
                stamped
            )
            self.assertLess(age.total_seconds(), 60)
        finally:
            probe.close()
            Path(self.tmp.name + ".probe").unlink(missing_ok=True)

    def test_fetch_many_tolerates_failures(self):
        def fetch(item):
            if item == 2:
                raise RuntimeError("flaky")
            return item * 10

        self.assertEqual(
            _fetch_many("thing", fetch, [1, 2, 3]), [10, None, 30]
        )

    def test_failed_injury_refresh_keeps_old_timestamp(self):
        """When no injury source lands, last_injuries_refresh keeps
        its old value so the dashboard shows the injury data's real
        age instead of a fresh-looking stamp."""
        probe = Store(self.tmp.name + ".probe2")
        probe.set_meta("last_injuries_refresh", "2026-11-30T00:00:00+00:00")
        args = Mock()
        args.full = False
        try:
            with (
                patch("ucl.cli.EspnClient", return_value=Mock()),
                patch("ucl.cli.Store", return_value=probe),
                patch("ucl.cli._refresh_league", return_value=([], [], [], True)),
                patch("ucl.cli._refresh_domestic", return_value={}),
                patch("ucl.cli._refresh_cups", return_value={}),
                patch("ucl.cli._refresh_injuries", return_value=False),
            ):
                self.assertEqual(cmd_refresh(args), 0)
            # cmd_refresh closes the store it was given; reopen
            # the same file to read the stamps back.
            check = Store(self.tmp.name + ".probe2")
            try:
                self.assertEqual(
                    check.get_meta("last_injuries_refresh"),
                    "2026-11-30T00:00:00+00:00",
                )
                # The league refresh landed and says so, even
                # though injuries did not.
                self.assertTrue(check.get_meta("last_refresh"))
            finally:
                check.close()
        finally:
            probe.close()
            Path(self.tmp.name + ".probe2").unlink(missing_ok=True)

    def test_refresh_that_lands_nothing_keeps_old_stamp(self):
        """ESPN down, cached fallbacks served: the refresh used
        to stamp last_refresh fresh anyway, re-labelling a stale
        table and XI as new data and waving them through the
        export's 48h guard."""
        probe = Store(self.tmp.name + ".probe3")
        probe.set_meta("last_refresh", "2026-12-15T00:00:00+00:00")
        probe.set_meta("last_full_refresh", "2026-12-15T00:00:00+00:00")
        args = Mock()
        args.full = True
        try:
            with (
                patch("ucl.cli.EspnClient", return_value=Mock()),
                patch("ucl.cli.Store", return_value=probe),
                patch("ucl.cli._refresh_league",
                      return_value=([], [], [], False)),
                patch("ucl.cli._refresh_domestic", return_value={}),
                patch("ucl.cli._refresh_cups", return_value={}),
                patch("ucl.cli._refresh_players", return_value=False),
                patch("ucl.cli._refresh_injuries", return_value=False),
            ):
                self.assertEqual(cmd_refresh(args), 1)
            check = Store(self.tmp.name + ".probe3")
            try:
                self.assertEqual(
                    check.get_meta("last_refresh"),
                    "2026-12-15T00:00:00+00:00")
                self.assertEqual(
                    check.get_meta("last_full_refresh"),
                    "2026-12-15T00:00:00+00:00")
            finally:
                check.close()
        finally:
            probe.close()
            Path(self.tmp.name + ".probe3").unlink(missing_ok=True)

    def test_collect_matches_skips_garbled_payloads(self):
        from ucl.cli import _collect_matches

        matches = _collect_matches(
            ["junk", {"events": "nope"}, None], "uefa.champions",
            [], set())
        self.assertEqual(matches, [])


if __name__ == "__main__":
    unittest.main()
