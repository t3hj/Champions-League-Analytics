"""Tests for the API-Football client (offline, fixture payloads)."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ucl.api_football import (
    ApiFootballClient,
    ApiFootballError,
    ApiFootballPlanError,
    classify_type,
    parse_errors,
    parse_injuries_response,
    parse_sidelined_response,
)

INJURIES_FIXTURE = {
    "get": "injuries",
    "parameters": {"league": "2", "season": "2026"},
    "errors": [],
    "results": 3,
    "paging": {"current": 1, "total": 1},
    "response": [
        {
            "player": {
                "id": 276, "name": "Harry Kane", "photo": "x",
                "type": "Injured", "reason": "Ankle Injury",
            },
            "team": {"id": 157, "name": "Bayern Munich", "logo": "x"},
            "fixture": {"id": 1, "timezone": "UTC",
                        "date": "2026-12-08T20:00:00+00:00", "timestamp": 1},
            "league": {"id": 2, "name": "UEFA Champions League",
                       "country": "World", "logo": "x", "flag": None,
                       "season": 2026},
            "coach": {"id": 1, "name": "Vincent Kompany", "photo": "x"},
        },
        {
            "player": {
                "id": 277, "name": "Michael Olise", "photo": "x",
                "type": "Doubtful", "reason": "Foot Injury",
            },
            "team": {"id": 157, "name": "Bayern Munich", "logo": "x"},
            "fixture": {"id": 1, "timezone": "UTC",
                        "date": "2026-12-08T20:00:00+00:00", "timestamp": 1},
            "league": {"id": 2, "name": "UEFA Champions League",
                       "country": "World", "logo": "x", "flag": None,
                       "season": 2026},
            "coach": {"id": 1, "name": "Vincent Kompany", "photo": "x"},
        },
        {
            "player": {
                "id": 278, "name": "Alphonso Davies", "photo": "x",
                "type": "Injured", "reason": "Hamstring Injury",
            },
            "team": {"id": 157, "name": "Bayern Munich", "logo": "x"},
            "fixture": {"id": 1, "timezone": "UTC",
                        "date": "2026-12-08T20:00:00+00:00", "timestamp": 1},
            "league": {"id": 2, "name": "UEFA Champions League",
                       "country": "World", "logo": "x", "flag": None,
                       "season": 2026},
            "coach": {"id": 1, "name": "Vincent Kompany", "photo": "x"},
        },
    ],
}

PLAN_ERROR_FIXTURE = {
    "get": "injuries",
    "parameters": {"league": "2", "season": "2026"},
    "errors": {
        "plan": "Free plans do not have access to this season, "
                "try from 2022 to 2024."
    },
    "results": 0,
    "paging": {"current": 1, "total": 1},
    "response": [],
}

SIDELINED_FIXTURE = {
    "get": "sidelined",
    "parameters": {"player": "276"},
    "errors": [],
    "results": 2,
    "paging": {"current": 1, "total": 1},
    "response": [
        {
            "player": {"id": 276, "name": "Harry Kane", "photo": "x",
                       "type": "Injured", "reason": "Ankle Injury"},
            "team": {"id": 157, "name": "Bayern Munich", "logo": "x"},
            "type": "Injured",
            "reason": "Ankle Injury",
            "start": "2026-11-20",
            "end": "2027-02-20",
        },
        {
            "player": {"id": 276, "name": "Harry Kane", "photo": "x",
                       "type": "Injured", "reason": "Ankle Injury"},
            "team": {"id": 157, "name": "Bayern Munich", "logo": "x"},
            "type": "Injured",
            "reason": "Ankle Injury",
            "start": "2025-01-10",
            "end": "2025-02-01",
        },
    ],
}


class TestClassifyType(unittest.TestCase):
    def test_injured_is_out(self):
        self.assertEqual(classify_type("Injured"), "OUT")

    def test_doubtful_is_doubt(self):
        self.assertEqual(classify_type("Doubtful"), "DOUBT")
        self.assertEqual(classify_type("Questionable"), "DOUBT")

    def test_suspended(self):
        self.assertEqual(classify_type("Suspended"), "SUSPENDED")

    def test_unknown_is_none(self):
        self.assertIsNone(classify_type("Something Else"))
        self.assertIsNone(classify_type(None))
        self.assertIsNone(classify_type(""))


class TestParseErrors(unittest.TestCase):
    def test_no_errors(self):
        self.assertIsNone(parse_errors({"errors": []}))
        self.assertIsNone(parse_errors({"errors": {}}))
        self.assertIsNone(parse_errors({}))

    def test_dict_errors(self):
        self.assertIn(
            "do not have access",
            parse_errors(PLAN_ERROR_FIXTURE),
        )

    def test_list_errors(self):
        self.assertEqual(
            parse_errors({"errors": ["bad request"]}), "bad request"
        )


class TestParseInjuries(unittest.TestCase):
    def test_parses_fixture(self):
        injuries = parse_injuries_response(INJURIES_FIXTURE)
        self.assertEqual(len(injuries), 3)
        kane = injuries[0]
        self.assertEqual(kane["name"], "Harry Kane")
        self.assertEqual(kane["status"], "OUT")
        self.assertEqual(kane["injury_type"], "Ankle Injury")
        self.assertEqual(kane["team_name"], "Bayern Munich")
        self.assertEqual(kane["api_football_player_id"], 276)
        self.assertEqual(injuries[1]["status"], "DOUBT")
        self.assertEqual(injuries[2]["name"], "Alphonso Davies")

    def test_plan_error_raises(self):
        with self.assertRaises(ApiFootballPlanError) as ctx:
            parse_injuries_response(PLAN_ERROR_FIXTURE)
        self.assertIn("do not have access", str(ctx.exception))

    def test_other_error_raises(self):
        with self.assertRaises(ApiFootballError):
            parse_injuries_response(
                {"errors": {"requests": "bad key"}, "response": []}
            )

    def test_empty_response_is_empty_list(self):
        self.assertEqual(
            parse_injuries_response({"errors": [], "response": []}), []
        )

    def test_skips_entries_without_player(self):
        raw = {"errors": [], "response": [{"player": {}, "team": {}}]}
        self.assertEqual(parse_injuries_response(raw), [])


class TestParseSidelined(unittest.TestCase):
    def test_latest_return_date(self):
        self.assertEqual(
            parse_sidelined_response(SIDELINED_FIXTURE), "2027-02-20"
        )

    def test_open_absence_has_no_return_date(self):
        raw = {"errors": [], "response": [
            {"start": "2026-11-20", "end": None},
        ]}
        self.assertIsNone(parse_sidelined_response(raw))

    def test_empty_is_none(self):
        self.assertIsNone(
            parse_sidelined_response({"errors": [], "response": []})
        )


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise ValueError(f"HTTP {self.status_code}")


class TestClient(unittest.TestCase):
    def _client(self, payload):
        session = Mock()
        session.get.return_value = FakeResponse(payload)
        return ApiFootballClient(api_key="test-key", session=session), session

    def test_league_injuries_calls_endpoint_with_key(self):
        client, session = self._client(INJURIES_FIXTURE)
        injuries = client.league_injuries()
        self.assertEqual(len(injuries), 3)
        url, kwargs = session.get.call_args[0][0], session.get.call_args[1]
        self.assertIn("/injuries", url)
        self.assertEqual(kwargs["params"], {"league": 2, "season": 2026})
        self.assertEqual(
            session.headers.update.call_args[0][0]["x-apisports-key"],
            "test-key",
        )

    def test_plan_error_from_client(self):
        client, _ = self._client(PLAN_ERROR_FIXTURE)
        with self.assertRaises(ApiFootballPlanError):
            client.league_injuries()

    def test_no_key_raises(self):
        with self.assertRaises(ValueError):
            ApiFootballClient(api_key=None, session=Mock())

    def test_sidelined_returns_date(self):
        client, _ = self._client(SIDELINED_FIXTURE)
        self.assertEqual(client.sidelined(276), "2027-02-20")

    def test_date_injuries_calls_endpoint_without_season(self):
        client, session = self._client(INJURIES_FIXTURE)
        injuries = client.date_injuries("2026-11-28")
        self.assertEqual(len(injuries), 3)
        url, kwargs = session.get.call_args[0][0], session.get.call_args[1]
        self.assertIn("/injuries", url)
        self.assertEqual(kwargs["params"], {"date": "2026-11-28"})
        self.assertNotIn("season", kwargs["params"])
        self.assertNotIn("league", kwargs["params"])

    def test_date_injuries_accepts_a_date_object(self):
        from datetime import date

        client, session = self._client(INJURIES_FIXTURE)
        client.date_injuries(date(2026, 11, 28))
        kwargs = session.get.call_args[1]
        self.assertEqual(kwargs["params"], {"date": "2026-11-28"})

    def test_date_injuries_plan_error(self):
        client, _ = self._client(PLAN_ERROR_FIXTURE)
        with self.assertRaises(ApiFootballPlanError):
            client.date_injuries("2026-11-28")


class TestCorruptInjuryFeeds(unittest.TestCase):
    def test_string_error_is_not_no_injuries(self):
        raw = {"errors": "Free plans do not have access to this "
                         "season, try from 2022 to 2024.",
               "response": []}
        with self.assertRaises(ApiFootballPlanError):
            parse_injuries_response(raw)
        self.assertIsNotNone(parse_errors([]))

    def test_corrupt_injury_rows_are_skipped(self):
        raw = {"errors": [], "response": [
            "x", {"player": "x"},
            {"player": {"id": 1, "name": 5}},
            {"player": {"id": 2, "name": "Real Player",
                        "type": "Injured"}, "team": "x"}]}
        injuries = parse_injuries_response(raw)
        self.assertEqual([i["name"] for i in injuries], ["Real Player"])
        self.assertIsNone(injuries[0]["team_name"])

    def test_latest_absence_decides_the_return_date(self):
        raw = {"errors": [], "response": [
            {"start": "2020-01-01", "end": None},
            {"start": "2026-12-01", "end": "2027-02-01"},
            {"start": "2026-01-01", "end": "9999-99-99"}]}
        self.assertEqual(parse_sidelined_response(raw), "2027-02-01")
        raw["response"].append({"start": "2027-01-05", "end": None})
        self.assertIsNone(parse_sidelined_response(raw))

if __name__ == "__main__":
    unittest.main()
