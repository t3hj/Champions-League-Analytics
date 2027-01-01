"""Tests for the FPL bootstrap client (offline, fixture payloads)."""

import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.fpl import (
    FplClient,
    classify_status,
    parse_bootstrap,
    parse_expected_return,
    parse_injury_news,
)

BOOTSTRAP_FIXTURE = {
    "teams": [
        {"id": 1, "name": "Arsenal"},
        {"id": 11, "name": "Man City"},
    ],
    "elements": [
        {
            "id": 1, "first_name": "Bukayo", "second_name": "Saka",
            "web_name": "Saka", "team": 1, "status": "i",
            "news": "Thigh injury - Expected back 20 Dec",
            "chance_of_playing_next_round": 0,
            "chance_of_playing_this_round": 0,
        },
        {
            "id": 2, "first_name": "David", "second_name": "Raya",
            "web_name": "Raya", "team": 1, "status": "d",
            "news": "Shoulder injury - 75% chance of playing",
            "chance_of_playing_next_round": 75,
            "chance_of_playing_this_round": 75,
        },
        {
            "id": 3, "first_name": "Erling", "second_name": "Haaland",
            "web_name": "Haaland", "team": 11, "status": "a",
            "news": "", "chance_of_playing_next_round": 100,
            "chance_of_playing_this_round": 100,
        },
        {
            # Loaned out, chance 0 — not an injury, must be skipped.
            "id": 4, "first_name": "Fabio", "second_name": "Vieira",
            "web_name": "Vieira", "team": 1, "status": "u",
            "news": "Has joined Porto on loan",
            "chance_of_playing_next_round": 0,
            "chance_of_playing_this_round": 0,
        },
        {
            # Suspended, not injured — skipped.
            "id": 5, "first_name": "Declan", "second_name": "Rice",
            "web_name": "Rice", "team": 1, "status": "s",
            "news": "Suspended until 03 Dec",
            "chance_of_playing_next_round": 0,
            "chance_of_playing_this_round": 0,
        },
    ],
}


class TestClassifyStatus(unittest.TestCase):
    def test_injured_is_out(self):
        self.assertEqual(classify_status("i"), "OUT")

    def test_doubtful_is_doubt(self):
        self.assertEqual(classify_status("d"), "DOUBT")

    def test_other_statuses_are_none(self):
        for status in ("a", "s", "u", "n", None, ""):
            self.assertIsNone(classify_status(status), status)


class TestParseExpectedReturn(unittest.TestCase):
    def test_expected_back_this_year(self):
        self.assertEqual(
            parse_expected_return(
                "Thigh injury - Expected back 20 Dec",
                today=date(2026, 11, 28),
            ),
            "2026-12-20",
        )

    def test_expected_back_next_year(self):
        # "20 Jan" in December means next January.
        self.assertEqual(
            parse_expected_return(
                "Knee injury - Expected back 20 Jan",
                today=date(2026, 12, 15),
            ),
            "2027-01-20",
        )

    def test_unknown_return_date(self):
        self.assertIsNone(
            parse_expected_return("Hamstring injury - Unknown return date")
        )
        self.assertIsNone(parse_expected_return(""))
        self.assertIsNone(parse_expected_return(None))

    def test_percentage_news_has_no_return(self):
        self.assertIsNone(
            parse_expected_return("Shoulder injury - 75% chance of playing")
        )


class TestParseInjuryNews(unittest.TestCase):
    def test_splits_type_and_return(self):
        injury_type, return_date = parse_injury_news(
            "Thigh injury - Expected back 20 Dec",
            today=date(2026, 11, 28),
        )
        self.assertEqual(injury_type, "Thigh injury")
        self.assertEqual(return_date, "2026-12-20")


class TestParseBootstrap(unittest.TestCase):
    def test_only_injuries_and_doubts(self):
        injuries = parse_bootstrap(
            BOOTSTRAP_FIXTURE, today=date(2026, 11, 28)
        )
        names = {i["name"]: i for i in injuries}
        self.assertEqual(set(names), {"Bukayo Saka", "David Raya"})
        self.assertEqual(names["Bukayo Saka"]["status"], "OUT")
        self.assertEqual(names["Bukayo Saka"]["team_name"], "Arsenal")
        self.assertEqual(
            names["Bukayo Saka"]["injury_type"], "Thigh injury"
        )
        self.assertEqual(
            names["Bukayo Saka"]["return_date"], "2026-12-20"
        )
        self.assertEqual(names["David Raya"]["status"], "DOUBT")
        self.assertEqual(
            names["David Raya"]["injury_type"], "Shoulder injury"
        )
        self.assertIsNone(names["David Raya"]["return_date"])


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class TestClient(unittest.TestCase):
    def test_injuries_from_bootstrap(self):
        session = Mock()
        session.get.return_value = FakeResponse(BOOTSTRAP_FIXTURE)
        client = FplClient(session=session)
        injuries = client.injuries()
        self.assertEqual(len(injuries), 2)
        self.assertIn("bootstrap-static", session.get.call_args[0][0])


class TestCorruptBootstrap(unittest.TestCase):
    def test_leap_day_return_rolls_to_next_leap_year(self):
        self.assertEqual(
            parse_expected_return(
                "Expected back 29 Feb", today=date(2027, 1, 1)),
            "2028-02-29")
        self.assertEqual(
            parse_expected_return(
                "Expected back 29 Feb", today=date(2028, 3, 1)),
            "2032-02-29")
        self.assertIsNone(parse_expected_return(
            "Expected back 31 Apr", today=date(2026, 1, 1)))

    def test_corrupt_rows_are_skipped_not_a_crash(self):
        self.assertEqual(parse_injury_news(123), (None, None))
        self.assertEqual(parse_bootstrap([]), [])
        rows = parse_bootstrap({
            "teams": [None, {"id": 1, "name": "Arsenal"}],
            "elements": [
                None,
                {"status": "i", "first_name": 123,
                 "second_name": "X", "team": 1, "news": 5},
            ],
        })
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "X")
        self.assertEqual(rows[0]["team_name"], "Arsenal")


    def test_negated_and_garbled_return_dates(self):
        from datetime import date
        from ucl.fpl import parse_expected_return
        today = date(2026, 11, 1)
        self.assertIsNone(parse_expected_return(
            "Thigh - Not expected back 20 Dec", today=today))
        self.assertIsNone(parse_expected_return(
            "Expected back 20 Decemberish", today=today))
        self.assertEqual(parse_expected_return(
            "Expected back 20 December", today=today), "2026-12-20")

    def test_doubt_with_zero_chance_is_out(self):
        self.assertEqual(classify_status(" d ", 0), "OUT")
        self.assertEqual(classify_status("I"), "OUT")

    def test_unhashable_ids_and_duplicates(self):
        rows = parse_bootstrap({
            "teams": [{"id": [1], "name": "X"}],
            "elements": [
                {"status": "i", "first_name": "A",
                 "second_name": "B", "team": [1]},
                {"status": "i", "first_name": "A",
                 "second_name": "B", "team": [1]},
            ],
        })
        self.assertEqual(len(rows), 1)


class TestReturnDateSpellings(unittest.TestCase):
    def test_ordinal_month_first_and_iso_returns_parse(self):
        from datetime import date
        from ucl.fpl import parse_expected_return
        today = date(2026, 11, 1)
        for news in ("Expected back 20th Dec",
                     "Expected back Dec 20",
                     "Expected back December 20, 2026",
                     "Expected return 20 Dec",
                     "Due back 20 Dec",
                     "Return date: 20 Dec",
                     "Expected back 2026-12-20"):
            self.assertEqual(
                parse_expected_return(news, today=today),
                "2026-12-20", news)
        self.assertIsNone(parse_expected_return(
            "Not expected back Dec 20", today=today))


if __name__ == "__main__":
    unittest.main()
