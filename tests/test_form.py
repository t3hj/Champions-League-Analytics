"""Tests for form helpers."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.form import form_string, head_to_head, last_results


def _match(date, home_id, away_id, home_score, away_score, state="post"):
    return {
        "espn_id": f"{date}-{home_id}-{away_id}",
        "league": "ucl",
        "date": date,
        "home_id": home_id,
        "home_name": f"Team {home_id}",
        "home_score": home_score,
        "away_id": away_id,
        "away_name": f"Team {away_id}",
        "away_score": away_score,
        "state": state,
    }


class TestLastResults(unittest.TestCase):
    def setUp(self):
        # Deliberately out of date order.
        self.matches = [
            _match("2026-11-25", "1", "2", 2, 0),   # team 1 win
            _match("2026-09-16", "3", "1", 1, 1),   # draw
            _match("2026-10-21", "1", "3", 0, 2),   # team 1 loss
            _match("2026-12-09", "2", "1", 1, 3),   # team 1 win
        ]

    def test_oldest_first(self):
        self.assertEqual(last_results(self.matches, "1"), ["D", "L", "W", "W"])

    def test_count_limits_to_most_recent(self):
        self.assertEqual(last_results(self.matches, "1", count=2), ["W", "W"])

    def test_unfinished_matches_ignored(self):
        matches = self.matches + [_match("2026-12-16", "1", "2", None, None, state="pre")]
        self.assertEqual(last_results(matches, "1"), ["D", "L", "W", "W"])

    def test_team_with_no_matches(self):
        self.assertEqual(last_results(self.matches, "99"), [])


class TestFormString(unittest.TestCase):
    def test_joined_results(self):
        matches = [
            _match("2026-09-16", "1", "2", 1, 0),
            _match("2026-09-30", "2", "1", 2, 2),
            _match("2026-10-21", "1", "2", 0, 1),
        ]
        self.assertEqual(form_string(matches, "1"), "WDL")

    def test_no_results_shows_dash(self):
        self.assertEqual(form_string([], "1"), "-")


class TestHeadToHead(unittest.TestCase):
    def setUp(self):
        self.matches = [
            _match("2026-11-25", "2", "1", 1, 1),
            _match("2026-09-16", "1", "2", 3, 1),
            _match("2026-10-21", "1", "3", 2, 0),          # different pairing
            _match("2026-12-09", "1", "2", None, None, state="pre"),  # not played
        ]

    def test_meetings_oldest_first_with_winners(self):
        meetings = head_to_head(self.matches, "1", "2")
        self.assertEqual(len(meetings), 2)
        self.assertEqual(meetings[0]["date"], "2026-09-16")
        self.assertEqual(meetings[0]["winner_id"], "1")
        self.assertEqual(meetings[1]["date"], "2026-11-25")
        self.assertIsNone(meetings[1]["winner_id"])

    def test_order_of_teams_does_not_matter(self):
        self.assertEqual(
            head_to_head(self.matches, "2", "1"),
            head_to_head(self.matches, "1", "2"),
        )

    def test_no_meetings(self):
        self.assertEqual(head_to_head(self.matches, "1", "99"), [])


    def test_duplicated_row_is_one_result(self):
        match = _match("2026-11-25", "1", "2", 2, 0)
        self.assertEqual(form_string([match, dict(match)], "1"), "W")
        self.assertEqual(
            len(head_to_head([match, dict(match)], "1", "2")), 1)
        self.assertEqual(last_results([match], "1", count="x"), [])


    def test_corrupt_rows_and_scores_are_not_results(self):
        # An extra column crashed Match(**row); True read
        # as a 1-1 draw. A whole string score is ESPN's own
        # spelling and is a result (see below).
        extra = dict(_match("2026-11-25", "1", "2", 2, 0), venue="X")
        self.assertEqual(last_results([extra], "1"), ["W"])
        for bad in (True, 1.5, -1, float("inf")):
            row = _match("2026-11-25", "1", "2", bad, 1)
            self.assertEqual(last_results([row], "1"), [], bad)
            self.assertEqual(head_to_head([row], "1", "2"), [], bad)
        self.assertEqual(last_results(["junk", None], "1"), [])
        self.assertEqual(
            last_results([extra], "1", count=True), [])

class TestFixtureIdentitySpellings(unittest.TestCase):
    def test_offset_spelling_of_one_fixture_counts_once(self):
        match = {"espn_id": None, "league": "uefa.champions",
                 "date": "2026-11-24T20:00:00Z", "home_id": 1,
                 "home_name": "A", "home_score": 2,
                 "away_id": 2, "away_name": "B",
                 "away_score": 0, "state": "post",
                 "round": "League phase"}
        # Same kickoff, written in another timezone.
        twin = dict(match, date="2026-11-24T22:00:00+02:00")
        self.assertEqual(form_string([match, twin], 1), "W")
        self.assertEqual(len(head_to_head([match, twin], 1, 2)), 1)

    def test_string_scores_are_results(self):
        # ESPN sends scores as strings; elimination read
        # "2" as a score while form dropped the result.
        matches = [_match("2026-11-24", "1", "2", "2", "0")]
        self.assertEqual(form_string(matches, "1"), "W")
        matches = [_match("2026-11-24", "1", "2", "2.5", "0")]
        self.assertEqual(form_string(matches, "1"), "-")


if __name__ == "__main__":
    unittest.main()


class TestTimezoneOrdering(unittest.TestCase):
    def test_form_orders_by_moment_not_date_text(self):
        # 23:00+02:00 is 21:00 UTC, before 22:00Z; lexical
        # sorting read the form backwards.
        matches = [
            _match("2026-11-24T23:00+02:00", "1", "2", 1, 0),
            _match("2026-11-24T22:00Z", "1", "2", 0, 1),
        ]
        self.assertEqual(form_string(matches, "1"), "WL")

    def test_state_casing_is_a_result_and_99_0_is_not(self):
        # Elimination accepted a POST state; form ignored it,
        # and a 99-0 glitch was a win here.
        matches = [
            _match("2026-11-24T20:00Z", "1", "2", 2, 1),
            _match("2026-11-25T20:00Z", "1", "2", 99, 0),
        ]
        matches[0]["state"] = "POST"
        self.assertEqual(form_string(matches, "1"), "W")
        meetings = head_to_head(matches, "1", "2")
        self.assertEqual(len(meetings), 1)
        self.assertEqual(meetings[0]["home_score"], 2)


class TestCanonicalIdentityRound32(unittest.TestCase):
    def test_id_spellings_and_huge_ids_do_not_crash(self):
        from ucl.models import canonical_id, instant, name_key
        self.assertEqual(canonical_id("+01"), "1")
        self.assertEqual(canonical_id("-0"), "0")
        self.assertEqual(canonical_id("9" * 5000), "9" * 5000)
        self.assertIsNone(canonical_id(10 ** 5000))
        self.assertIsNone(canonical_id(1e308))
        self.assertEqual(name_key("Jean_Pierre"), name_key("Jean Pierre"))
        self.assertEqual(name_key("O`Neil"), name_key("O'Neil"))
        self.assertEqual(canonical_id("1.0"), "1")
        self.assertEqual(canonical_id("ABC"), canonical_id("abc"))
        self.assertEqual(
            name_key("Jean\u2014Pierre"), name_key("Jean Pierre"))
        self.assertEqual(name_key("Al\u00b7Sadd"), name_key("Al Sadd"))
        self.assertEqual(
            name_key("O\u02bcNeil"), name_key("O'Neil"))
        # Invisible characters, lookalike letters and the
        # remaining apostrophe spellings are one footballer,
        # not a second XI slot.
        self.assertEqual(
            name_key("Pedri\u200bnho"), name_key("Pedrinho"))
        self.assertEqual(
            name_key("Pedrinho\u202e"), name_key("Pedrinho"))
        self.assertEqual(
            name_key("Pedrinh\u043e"), name_key("Pedrinho"))
        self.assertEqual(
            name_key("O\u00b4Neil"), name_key("O'Neil"))
        self.assertEqual(
            name_key("O\u02bbNeil"), name_key("O'Neil"))
        self.assertEqual(
            instant("2026-11-24T22:00z"),
            instant("2026-11-24T22:00Z"))

    def test_form_and_head_to_head_read_id_spellings(self):
        matches = [
            _match("2026-11-24T20:00Z", "01", 2, 2, 0),
            # Same match, id spelled another way: one win.
            dict(_match("2026-11-24T20:00Z", 1, "02", 2, 0),
                 espn_id="+1"),
            _match("2026-11-25T20:00Z", 1.0, 2, 0, 1),
        ]
        matches[0]["espn_id"] = 1
        matches[2]["espn_id"] = 2
        self.assertEqual(form_string(matches, 1), "WL")
        self.assertEqual(len(head_to_head(matches, "01", 2.0)), 2)
        self.assertEqual(head_to_head(matches, 1, "01"), [])
        self.assertEqual(last_results(matches, "1", count="9" * 5000), [])


class TestExtremeOffsetDates(unittest.TestCase):
    def test_offset_past_calendar_end_is_unreadable_not_a_crash(self):
        from ucl.models import utc_date
        self.assertIsNone(utc_date("9999-12-31T23:59:59-12:00"))
        self.assertIsNone(utc_date("0001-01-01T00:00+14:00"))
        matches = [
            dict(_match("9999-12-31T23:59:59-12:00",
                        "1", "2", 2, 0), espn_id=None),
        ]
        self.assertEqual(form_string(matches, "1"), "W")
        self.assertEqual(len(head_to_head(matches, "1", "2")), 1)


class TestUnreadableFixtureDates(unittest.TestCase):
    def test_unreadable_date_spellings_count_once(self):
        def row(date):
            return dict(_match(date, "1", "2", 2, 0),
                        espn_id=None)

        for dates in ((None, ""), (None, "  "), ("TBC", "tbc "),
                      ([], None), ({}, "")):
            matches = [row(date) for date in dates]
            self.assertEqual(form_string(matches, "1"), "W")
            self.assertEqual(
                len(head_to_head(matches, "1", "2")), 1)
        # Distinct readable dates stay two meetings.
        matches = [row("2026-11-24T20:00Z"),
                   row("2026-11-25T20:00Z")]
        self.assertEqual(form_string(matches, "1"), "WW")
