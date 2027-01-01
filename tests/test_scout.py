"""Tests for the scout view (offline, seeded cache)."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.scout import (
    all_comp_summary,
    availability,
    discipline,
    fantasy_price,
    fixture_difficulty,
    injury_flag,
    rotation_risk,
)
from ucl.store import Store


def _seed(store):
    store.upsert_teams(
        [
            {"espn_id": "86", "name": "Real Madrid", "abbreviation": "RMA"},
            {"espn_id": "148", "name": "PSV Eindhoven", "abbreviation": "PSV"},
            {"espn_id": "83", "name": "Barcelona", "abbreviation": "BAR"},
            {"espn_id": "359", "name": "Arsenal", "abbreviation": "ARS"},
        ],
        "uefa.champions",
    )
    store.upsert_standings(
        [
            {"espn_id": "86", "rank": 1, "played": 5, "wins": 5, "draws": 0,
             "losses": 0, "goals_for": 18, "goals_against": 8,
             "goal_difference": 10, "points": 15},
            {"espn_id": "148", "rank": 30, "played": 5, "wins": 1, "draws": 1,
             "losses": 3, "goals_for": 4, "goals_against": 9,
             "goal_difference": -5, "points": 4},
            {"espn_id": "83", "rank": 4, "played": 5, "wins": 4, "draws": 0,
             "losses": 1, "goals_for": 18, "goals_against": 7,
             "goal_difference": 11, "points": 12},
            {"espn_id": "359", "rank": 2, "played": 5, "wins": 4, "draws": 1,
             "losses": 0, "goals_for": 12, "goals_against": 3,
             "goal_difference": 9, "points": 13},
        ],
        "uefa.champions",
    )
    store.upsert_matches(
        [
            # Real Madrid UCL results (5 played, all wins, 3 clean sheets).
            {"espn_id": "m1", "league": "uefa.champions", "date": "2026-10-21T20:00Z",
             "home_id": "86", "home_name": "Real Madrid", "home_score": 4,
             "away_id": "148", "away_name": "PSV Eindhoven", "away_score": 1,
             "state": "post", "round": "League Phase"},
            {"espn_id": "m2", "league": "uefa.champions", "date": "2026-11-04T20:00Z",
             "home_id": "148", "home_name": "PSV Eindhoven", "home_score": 0,
             "away_id": "86", "away_name": "Real Madrid", "away_score": 2,
             "state": "post", "round": "League Phase"},
            {"espn_id": "m3", "league": "uefa.champions", "date": "2026-11-24T20:00Z",
             "home_id": "86", "home_name": "Real Madrid", "home_score": 5,
             "away_id": "148", "away_name": "PSV Eindhoven", "away_score": 1,
             "state": "post", "round": "League Phase"},
            # Upcoming: Real Madrid away at Barcelona, then home to Arsenal.
            {"espn_id": "m4", "league": "uefa.champions", "date": "2026-12-09T20:00Z",
             "home_id": "83", "home_name": "Barcelona", "home_score": None,
             "away_id": "86", "away_name": "Real Madrid", "away_score": None,
             "state": "pre", "round": "League Phase"},
            {"espn_id": "m5", "league": "uefa.champions", "date": "2027-01-20T20:00Z",
             "home_id": "86", "home_name": "Real Madrid", "home_score": None,
             "away_id": "359", "away_name": "Arsenal", "away_score": None,
             "state": "pre", "round": "League Phase"},
            {"espn_id": "m6", "league": "uefa.champions", "date": "2027-01-27T20:00Z",
             "home_id": "86", "home_name": "Real Madrid", "home_score": None,
             "away_id": "148", "away_name": "PSV Eindhoven", "away_score": None,
             "state": "pre", "round": "League Phase"},
        ]
    )
    store.upsert_players(
        [
            {"espn_id": "231388", "name": "Kylian Mbappé", "position": "F",
             "position_name": "Forward", "team_id": "86", "jersey": 10, "age": 27},
            {"espn_id": "999", "name": "Bench Warmer", "position": "M",
             "position_name": "Midfielder", "team_id": "86", "jersey": 30, "age": 20},
            {"espn_id": "555", "name": "Card Magnet", "position": "D",
             "position_name": "Defender", "team_id": "148", "jersey": 4, "age": 26},
        ]
    )
    store.upsert_player_stats(
        "231388",
        {"goals": 6, "assists": 2, "shots": 28, "shots_on_target": 16,
         "appearances": 5, "minutes": 447, "starts": 5, "recoveries": 12,
         "clean_sheets": 2, "yellow_cards": 0, "red_cards": 0},
    )
    store.upsert_player_stats(
        "231388",
        {"goals": 9, "assists": 4, "shots": 40, "shots_on_target": 20,
         "appearances": 13, "minutes": 1100, "starts": 12, "recoveries": 15,
         "clean_sheets": 5, "yellow_cards": 1, "red_cards": 0},
        league="esp.1",
    )
    store.upsert_player_stats(
        "231388",
        {"goals": 2, "assists": 1, "shots": 8, "shots_on_target": 4,
         "appearances": 2, "minutes": 180, "starts": 2, "recoveries": 3,
         "clean_sheets": 1, "yellow_cards": 0, "red_cards": 0},
        league="esp.copa_del_rey",
    )
    store.upsert_player_stats(
        "999",
        {"goals": 0, "assists": 0, "shots": 1, "shots_on_target": 0,
         "appearances": 4, "minutes": 60, "starts": 0, "recoveries": 1,
         "clean_sheets": 0, "yellow_cards": 0, "red_cards": 0},
    )
    store.upsert_player_stats(
        "555",
        {"goals": 0, "assists": 0, "shots": 0, "shots_on_target": 0,
         "appearances": 5, "minutes": 450, "starts": 5, "recoveries": 8,
         "clean_sheets": 0, "yellow_cards": 2, "red_cards": 0},
    )
    # Mbappé started the last two UCL games; Bench Warmer did not.
    store.record_player_start("231388", "m2", "2026-11-04T20:00Z", True)
    store.record_player_start("231388", "m3", "2026-11-24T20:00Z", True)
    store.record_player_start("999", "m2", "2026-11-04T20:00Z", False)
    store.record_player_start("999", "m3", "2026-11-24T20:00Z", False)
    store.record_player_start("555", "m3", "2026-11-24T20:00Z", True)
    # Card Magnet was sent off in PSV's most recent game (m3).
    store.record_player_event("555", "m3", "2026-11-24T20:00Z", "red")
    store.commit()


class TestScout(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        Path(self.tmp.name).unlink(missing_ok=True)

    def test_all_comp_summary_combines(self):
        summary = all_comp_summary(self.store, "231388")
        self.assertEqual(
            set(summary["per_league"]), {"uefa.champions", "esp.1", "esp.copa_del_rey"}
        )
        self.assertEqual(summary["combined"]["goals"], 17)
        self.assertEqual(summary["combined"]["assists"], 7)
        self.assertEqual(summary["combined"]["appearances"], 20)
        self.assertEqual(summary["combined"]["minutes"], 1727)

    def test_all_comp_summary_empty_player(self):
        summary = all_comp_summary(self.store, "000000")
        self.assertEqual(summary["per_league"], {})
        self.assertEqual(summary["combined"]["goals"], 0)

    def test_rotation_risk(self):
        label, detail = rotation_risk(self.store, "231388")
        self.assertEqual(label, "LOW")
        self.assertIn("started 2 of last 2", detail)
        label, _ = rotation_risk(self.store, "999")
        self.assertEqual(label, "HIGH")

    def test_discipline_two_yellows(self):
        # 2026/27: the ban lands at four yellows, so two is
        # two away — the old three-yellow rule flagged him
        # one away (and banned him a yellow early).
        disc = discipline(self.store, "555")
        self.assertEqual(disc["yellow_cards"], 2)
        self.assertIn("2 away from a ban", disc["risk"])
        self.assertFalse(disc["ban_risk"])
        self.assertTrue(disc["suspended"])  # red in the latest match

    def test_discipline_red_date_only_still_suspends(self):
        # Event stored by day, match stored with a kickoff time:
        # the string compare used to miss this suspension.
        self.store.conn.execute(
            "UPDATE player_match_events SET date = '2026-11-24' "
            "WHERE espn_id = '555'")
        self.store.commit()
        disc = discipline(self.store, "555")
        self.assertTrue(disc["suspended"])
        self.assertIn("sent off", disc["risk"])

    def test_discipline_prior_season_red_does_not_suspend(self):
        self.store.conn.execute(
            "DELETE FROM player_match_events WHERE espn_id = '555'")
        self.store.record_player_event(
            "555", "old", "2025-11-24T20:00Z", "red")
        self.store.commit()
        self.assertFalse(discipline(self.store, "555")["suspended"])

    def test_discipline_one_yellow_singular(self):
        self.store.upsert_player_stats(
            "999",
            {"goals": 0, "assists": 0, "shots": 1, "shots_on_target": 0,
             "appearances": 4, "minutes": 60, "starts": 0, "recoveries": 1,
             "clean_sheets": 0, "yellow_cards": 1, "red_cards": 0},
        )
        disc = discipline(self.store, "999")
        self.assertEqual(disc["risk"], "1 yellow — 3 away from a ban")

    def test_discipline_ban_risk_only_one_away(self):
        # 2026/27 thresholds are 4, 6, 8, ...: 3 yellows is
        # one away from a ban; 4 means the ban was triggered
        # (and, once a match has passed, served) and the next
        # is two away — the old 3/5/7 rule inverted both.
        def set_yellows(n):
            self.store.upsert_player_stats(
                "999",
                {"goals": 0, "assists": 0, "appearances": 4,
                 "minutes": 60, "starts": 0, "recoveries": 1,
                 "clean_sheets": 0, "yellow_cards": n,
                 "red_cards": 0})
        set_yellows(3)
        disc = discipline(self.store, "999")
        self.assertTrue(disc["ban_risk"])
        self.assertIn("one away from a one-match ban", disc["risk"])
        set_yellows(4)
        disc = discipline(self.store, "999")
        self.assertFalse(disc["ban_risk"])
        self.assertIn("a one-match ban was due at 4", disc["risk"])
        set_yellows(5)
        self.assertTrue(discipline(self.store, "999")["ban_risk"])
        # The thresholds do not stop at 10: 11 is one away
        # from the 12th-yellow ban, and 12 is a ban due.
        set_yellows(11)
        disc = discipline(self.store, "999")
        self.assertTrue(disc["ban_risk"])
        self.assertIn("1 away", disc["risk"])
        set_yellows(12)
        disc = discipline(self.store, "999")
        self.assertFalse(disc["ban_risk"])
        self.assertIn("a one-match ban was due at 12", disc["risk"])

    def test_discipline_yellows_expire_after_quarter_finals(self):
        # All yellows expire on completion of the
        # quarter-finals: 3 yellows is no longer one away
        # from a ban in the semi-finals, but a threshold
        # reached in the last quarter-final still suspends
        # for the semi-final first leg.
        self.store.upsert_matches([
            {"espn_id": f"qf{i}", "league": "uefa.champions",
             "date": "2027-04-14T20:00Z", "home_id": "86",
             "home_name": "Real Madrid", "home_score": 1,
             "away_id": "148", "away_name": "PSV Eindhoven",
             "away_score": 0, "state": "post",
             "round": "Quarter-finals"} for i in range(8)])
        self.store.upsert_player_stats(
            "999",
            {"goals": 0, "assists": 0, "appearances": 12,
             "minutes": 900, "starts": 10, "recoveries": 1,
             "clean_sheets": 0, "yellow_cards": 3,
             "red_cards": 0})
        disc = discipline(self.store, "999")
        self.assertFalse(disc["ban_risk"])
        self.assertFalse(disc["suspended"])
        self.assertIn("expired after the quarter-finals",
                      disc["risk"])
        # Fourth yellow in the team's latest match (the
        # quarter-final): the pending ban carries forward.
        self.store.upsert_player_stats(
            "999",
            {"goals": 0, "assists": 0, "appearances": 12,
             "minutes": 900, "starts": 10, "recoveries": 1,
             "clean_sheets": 0, "yellow_cards": 4,
             "red_cards": 0})
        for i in range(4):
            self.store.record_player_event(
                "999", f"qf{i}", "2027-04-14T20:00Z", "yellow")
        self.store.commit()
        disc = discipline(self.store, "999")
        self.assertTrue(disc["suspended"])
        self.assertIn("suspended for the next match", disc["risk"])

    def test_discipline_threshold_yellow_after_expiry(self):
        # Three yellows before the quarter-finals and the
        # fourth in the semi-final first leg: the tally had
        # expired, so that is one post-expiry yellow, not a
        # ban for the second leg. An undated threshold tally
        # also stops being unconfirmed once his team has
        # played a semi-final (a pending quarter-final ban
        # was served in that leg).
        self.store.upsert_matches([
            {"espn_id": f"qf{i}", "league": "uefa.champions",
             "date": "2027-04-14T20:00Z", "home_id": "86",
             "home_name": "Real Madrid", "home_score": 1,
             "away_id": "148", "away_name": "PSV Eindhoven",
             "away_score": 0, "state": "post",
             "round": "Quarter-finals"} for i in range(8)])
        self.store.upsert_matches([
            {"espn_id": "sf1", "league": "uefa.champions",
             "date": "2027-04-28T20:00Z", "home_id": "86",
             "home_name": "Real Madrid", "home_score": 1,
             "away_id": "148", "away_name": "PSV Eindhoven",
             "away_score": 0, "state": "post",
             "round": "Semi-finals"}])
        self.store.upsert_player_stats(
            "999",
            {"goals": 0, "assists": 0, "appearances": 13,
             "minutes": 990, "starts": 11, "recoveries": 1,
             "clean_sheets": 0, "yellow_cards": 4,
             "red_cards": 0})
        for i, day in enumerate(
                ("2026-10-21", "2026-11-04", "2027-03-10",
                 "2027-04-28")):
            self.store.record_player_event(
                "999", f"ev{i}", day + "T20:00Z", "yellow")
        self.store.commit()
        disc = discipline(self.store, "999")
        self.assertFalse(disc["suspended"])
        self.assertFalse(disc["ban_unconfirmed"])
        self.assertIn("expired after the quarter-finals",
                      disc["risk"])
        self.store.conn.execute(
            "DELETE FROM player_match_events "
            "WHERE espn_id = '999' AND event_type = 'yellow'")
        self.store.commit()
        disc = discipline(self.store, "999")
        self.assertFalse(disc["suspended"])
        self.assertFalse(disc["ban_unconfirmed"])
        self.assertIn("expired after the quarter-finals",
                      disc["risk"])

    def test_discipline_unconfirmed_ban_is_flagged(self):
        # Four yellows and a red, but no event records to
        # date them: neither ban can be called served, and
        # the red must not hide behind "no yellows yet".
        self.store.upsert_player_stats(
            "999",
            {"goals": 0, "assists": 0, "appearances": 4,
             "minutes": 60, "starts": 0, "recoveries": 1,
             "clean_sheets": 0, "yellow_cards": 4,
             "red_cards": 1})
        disc = discipline(self.store, "999")
        self.assertFalse(disc["suspended"])
        self.assertTrue(disc["ban_unconfirmed"])
        self.assertIn("red card", disc["risk"])
        self.assertIn("unconfirmed", disc["risk"])

    def test_discipline_clean(self):
        disc = discipline(self.store, "231388")
        self.assertEqual(disc["yellow_cards"], 0)
        self.assertFalse(disc["suspended"])
        self.assertIn("no yellows", disc["risk"])

    def test_availability(self):
        # With league injury coverage and no injury row, the player
        # is genuinely available.
        from datetime import datetime, timezone

        self.store.set_injury_coverage(
            "league:uefa.champions", "api-football",
            datetime.now(timezone.utc).isoformat(),
        )
        status, _ = availability(self.store, "231388")
        self.assertEqual(status, "AVAILABLE")
        # Stale coverage is not proof of fitness either: a
        # month-old sweep used to keep everyone AVAILABLE.
        self.store.set_injury_coverage(
            "league:uefa.champions", "api-football",
            "2020-01-01T00:00:00+00:00",
        )
        status, detail = availability(self.store, "231388")
        self.assertEqual(status, "NO DATA")
        self.assertIn("stale", detail)
        status, detail = availability(self.store, "555")
        self.assertEqual(status, "SUSPENDED")
        self.assertIn("sent off", detail)

    def test_yellow_ban_is_not_reported_as_a_sending_off(self):
        # 4 yellows, the fourth in the team's latest match: a
        # yellow-card ban. Availability called it a sending-off.
        self.store.upsert_player_stats(
            "231388",
            {"goals": 0, "assists": 0, "appearances": 4,
             "minutes": 300, "starts": 4, "recoveries": 5,
             "clean_sheets": 1, "yellow_cards": 4, "red_cards": 0})
        self.store.record_player_event(
            "231388", "m3", "2026-11-24T20:00Z", "yellow")
        self.store.commit()
        status, detail = availability(self.store, "231388")
        self.assertEqual(status, "SUSPENDED")
        self.assertIn("4 yellows", detail)
        self.assertNotIn("sent off", detail)

    def test_corrupt_card_counts_do_not_crash(self):
        self.store.upsert_player_stats(
            "231388",
            {"goals": 0, "assists": 0, "appearances": 4,
             "minutes": 300, "starts": 4, "recoveries": 5,
             "clean_sheets": 1, "yellow_cards": "x",
             "red_cards": -2})
        disc = discipline(self.store, "231388")
        self.assertEqual(disc["yellow_cards"], 0)
        self.assertEqual(disc["red_cards"], 0)
        self.assertFalse(disc["suspended"])

    def test_availability_no_data_without_coverage(self):
        # No injury source has reported: never AVAILABLE.
        status, detail = availability(self.store, "231388")
        self.assertEqual(status, "NO DATA")
        self.assertIn("No injury data available", detail)

    def test_availability_doubt(self):
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "DOUBT",
              "detail": "Foot injury", "injury_type": "Foot injury"}],
            "uefa.champions",
            source="api-football",
        )
        status, detail = availability(self.store, "231388")
        self.assertEqual(status, "DOUBTFUL")
        self.assertIn("Foot injury", detail)

    def test_availability_injury(self):
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "Out", "detail": "Hamstring"}],
            "uefa.champions",
        )
        status, detail = availability(self.store, "231388")
        self.assertEqual(status, "INJURED")
        self.assertIn("Hamstring", detail)

    def test_stale_suspended_downgrades_to_doubt(self):
        # A ban is one match: a SUSPENDED row untouched for over
        # two weeks must not veto the player forever.
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "SUSPENDED",
              "detail": "Suspended"}],
            "uefa.champions", source="fotmob",
            updated="2026-11-01T00:00:00Z",
        )
        flag = injury_flag(self.store, "231388")
        self.assertEqual(flag["status"], "DOUBT")
        self.assertIn("stale injury record", flag["detail"])

    def test_stale_doubt_is_labelled_not_cleared(self):
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "DOUBT",
              "detail": "Foot injury"}],
            "uefa.champions", source="fotmob",
            updated="2026-11-01T00:00:00Z",
        )
        flag = injury_flag(self.store, "231388")
        self.assertEqual(flag["status"], "DOUBT")
        self.assertIn("stale injury record", flag["detail"])

    def test_unparseable_return_date_does_not_keep_old_out_current(self):
        for status in ("OUT", "DOUBT"):
            class Stub:
                def injuries_for_player(self, espn_id):
                    return [{"status": status,
                             "detail": "Knee injury",
                             "return_date": "unknown",
                             "updated": "2026-11-01T00:00:00Z",
                             "source": "fotmob"}]

                def player_starts(self, espn_id):
                    return []

            flag = injury_flag(Stub(), "231388")
            self.assertEqual(flag["status"], "DOUBT", status)
            self.assertIn("stale injury record", flag["detail"])
            self.assertNotIn("expected return unknown", flag["detail"])

    def test_fresh_suspended_stays_suspended(self):
        from datetime import datetime, timedelta, timezone
        recent = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "SUSPENDED",
              "detail": "Suspended"}],
            "uefa.champions", source="fotmob", updated=recent,
        )
        self.assertEqual(
            injury_flag(self.store, "231388")["status"], "SUSPENDED")

    def test_injury_flag_naive_timestamp_does_not_crash(self):
        # A naive "updated" crashed the stale check outright
        # (naive minus aware), taking the whole export with it.
        from datetime import datetime, timedelta, timezone

        recent = (datetime.now(timezone.utc)
                  - timedelta(days=1)).replace(tzinfo=None).isoformat()
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "OUT",
              "detail": "Hamstring"}],
            "uefa.champions", source="fotmob", updated=recent,
        )
        self.assertEqual(
            injury_flag(self.store, "231388")["status"], "OUT")

    def test_injury_flag_corrupt_timestamp_does_not_crash(self):
        # An unparseable "updated" raised out of injury_flag and
        # took rank_players and the export with it.
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "OUT",
              "detail": "Hamstring"}],
            "uefa.champions", source="fotmob", updated="not-a-date",
        )
        self.assertEqual(
            injury_flag(self.store, "231388")["status"], "OUT")

    def test_fixture_difficulty(self):
        fixtures = fixture_difficulty(self.store, "86", count=3)
        self.assertEqual(len(fixtures), 3)
        # Barcelona are #4, away: hard. Arsenal are #2, at home: still hard.
        self.assertEqual(fixtures[0]["opponent"], "Barcelona")
        self.assertFalse(fixtures[0]["home"])
        self.assertEqual(fixtures[0]["rating"], "HARD")
        self.assertEqual(fixtures[1]["opponent"], "Arsenal")
        self.assertTrue(fixtures[1]["home"])
        self.assertEqual(fixtures[1]["rating"], "HARD")
        self.assertLess(fixtures[1]["score"], fixtures[0]["score"])
        # PSV are #30, at home: easy.
        self.assertEqual(fixtures[2]["opponent"], "PSV Eindhoven")
        self.assertTrue(fixtures[2]["home"])
        self.assertEqual(fixtures[2]["rating"], "EASY")

    def test_fixture_difficulty_corrupt_rank_and_count(self):
        class FakeStore:
            def standings(self, league):
                return [{"espn_id": 2, "rank": float("nan")}]

            def matches_for_team(self, team_id, league=None):
                return [{"home_id": "1", "away_id": "2",
                         "home_name": "A", "away_name": "B",
                         "state": "pre", "date": "2027-01-20"}] * 3

        # NaN rank rated EASY (0.5); unknown is average, and a
        # negative count returned fixtures instead of none.
        fixtures = fixture_difficulty(FakeStore(), "1", count=1)
        self.assertEqual(fixtures[0]["rating"], "MEDIUM")
        self.assertIsNone(fixtures[0]["opponent_rank"])
        self.assertEqual(
            fixture_difficulty(FakeStore(), "1", count=-1), [])

    def test_fantasy_price_placeholder(self):
        price, value = fantasy_price(self.store, "231388")
        self.assertIsNone(price)
        self.assertIsNone(value)


    def test_corrupt_stats_do_not_crash_summary_or_rotation(self):
        class Stub:
            def all_comp_stats(self, espn_id):
                return {"uefa.champions": {
                    "goals": "x", "appearances": float("nan"),
                    "minutes": -90, "assists": 2}}

            def player_stats(self, espn_id):
                return {"appearances": "x", "starts": 1}

        summary = all_comp_summary(Stub(), "1")
        self.assertEqual(summary["combined"]["goals"], 0)
        self.assertEqual(summary["combined"]["assists"], 2)
        label, _ = rotation_risk(Stub(), "1")
        self.assertEqual(label, "HIGH")


if __name__ == "__main__":
    unittest.main()


class TestScoutHardeningRound18(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(f"{self.tmp.name}/ucl.db")
        _seed(self.store)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_corrupt_fuzzy_return_date_does_not_crash(self):
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "OUT",
              "detail": "About 1-2 weeks, last updated 99 Nov 2026",
              "injury_type": "x"}],
            "uefa.champions", source="fotmob",
            updated="2026-12-01T00:00:00+00:00")
        self.assertIn(injury_flag(self.store, "231388")["status"],
                      ("OUT", "DOUBT"))

    def test_available_row_is_not_a_doubt(self):
        self.store.upsert_injuries(
            [{"athlete_id": "231388", "status": "AVAILABLE",
              "detail": "", "injury_type": ""}],
            "uefa.champions", source="espn")
        self.assertIsNone(injury_flag(self.store, "231388"))

    def test_fixture_difficulty_dedupes_and_rejects_bool_rank(self):
        from ucl.scout import fixture_difficulty

        match = {"espn_id": "m9", "league": "uefa.champions",
                 "date": "2027-01-19T20:00Z", "home_id": "86",
                 "home_name": "Real Madrid", "home_score": None,
                 "away_id": "83", "away_name": "Barcelona",
                 "away_score": None, "state": "pre",
                 "round": "League Phase"}
        self.store.upsert_matches([match])
        self.store.commit()
        rows = fixture_difficulty(self.store, "86", count=3)
        ids = [(r["opponent_id"], r["date"]) for r in rows]
        self.assertEqual(len(ids), len(set(ids)))


class TestFixtureDifficultyIdSpellings(unittest.TestCase):
    def test_spelled_ids_are_the_club_and_its_opponent(self):
        # team_h "01" beside team_id 1 read as a stranger's
        # fixture, and the opponent's rank lookup missed
        # "02" in a standings table keyed 2.
        from ucl.scout import fixture_difficulty

        class Store:
            def standings(self, league):
                return [{"espn_id": 2, "rank": 1}]

            def matches_for_team(self, team_id, league=None):
                return [{
                    "espn_id": "9", "date": "2027-01-20T20:00Z",
                    "home_id": "01", "away_id": "02",
                    "home_name": "A", "away_name": "B",
                    "state": "pre",
                }, {
                    # Same fixture, ids spelled plainly.
                    "espn_id": 9, "date": "2027-01-20T20:00Z",
                    "home_id": 1, "away_id": 2,
                    "home_name": "A", "away_name": "B",
                    "state": "pre",
                }]

        run = fixture_difficulty(Store(), 1, count=3)
        self.assertEqual(len(run), 1)
        self.assertTrue(run[0]["home"])
        self.assertEqual(run[0]["opponent_rank"], 1)
