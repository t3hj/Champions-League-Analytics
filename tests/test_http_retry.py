"""Tests for the shared HTTP retry helper (offline, mock sessions)."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import requests

from ucl.http_retry import fetch_json


def _response(status=200, payload=None, headers=None):
    response = Mock()
    response.status_code = status
    response.headers = headers or {}
    response.json.return_value = payload or {"ok": True}
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(
            f"{status}", response=response
        )
    else:
        response.raise_for_status.return_value = None
    return response


class TestFetchJson(unittest.TestCase):
    def test_success_first_try(self):
        session = Mock()
        session.get.return_value = _response()
        self.assertEqual(fetch_json(session, "https://x"), {"ok": True})
        self.assertEqual(session.get.call_count, 1)

    def test_retries_429_then_succeeds(self):
        session = Mock()
        session.get.side_effect = [
            _response(429, headers={"Retry-After": "7"}),
            _response(),
        ]
        with patch("ucl.http_retry.sleep") as sleep:
            self.assertEqual(
                fetch_json(session, "https://x"), {"ok": True}
            )
        sleep.assert_called_once_with(7.0)

    def test_401_fails_fast_without_retrying(self):
        # FotMob's current behaviour: retrying a refusal only
        # wastes time against the same wall.
        session = Mock()
        session.get.return_value = _response(401)
        with patch("ucl.http_retry.sleep") as sleep:
            with self.assertRaises(requests.HTTPError):
                fetch_json(session, "https://x", retries=3)
        self.assertEqual(session.get.call_count, 1)
        sleep.assert_not_called()

    def test_connection_errors_retry_with_backoff(self):
        session = Mock()
        session.get.side_effect = requests.ConnectionError("down")
        with patch("ucl.http_retry.sleep") as sleep:
            with self.assertRaises(requests.ConnectionError):
                fetch_json(session, "https://x", retries=2)
        self.assertEqual(session.get.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        first, second = (c[0][0] for c in sleep.call_args_list)
        self.assertLess(first, second)

    def test_permanent_refusal_raised_by_get_fails_fast(self):
        refused = _response(403)
        session = Mock()
        session.get.side_effect = [
            requests.HTTPError("403", response=refused),
            _response(),
        ]
        with patch("ucl.http_retry.sleep") as sleep:
            with self.assertRaises(requests.HTTPError):
                fetch_json(session, "https://x", retries=3)
        self.assertEqual(session.get.call_count, 1)
        sleep.assert_not_called()

    def test_float_and_string_statuses_are_statuses(self):
        for status in (429.0, "500"):
            refused = _response(200)
            refused.status_code = status
            refused.raise_for_status.return_value = None
            session = Mock()
            session.get.side_effect = [refused, _response()]
            with patch("ucl.http_retry.sleep"):
                self.assertEqual(
                    fetch_json(session, "https://x", retries=1),
                    {"ok": True})
            self.assertEqual(session.get.call_count, 2)


class TestCorruptRetryInputs(unittest.TestCase):
    def test_negative_retry_after_does_not_crash_sleep(self):
        session = Mock()
        session.get.side_effect = [
            _response(429, headers={"Retry-After": "-5"}),
            _response(),
        ]
        with patch("ucl.http_retry.sleep") as sleep:
            self.assertEqual(
                fetch_json(session, "https://x"), {"ok": True})
        sleep.assert_called_once_with(0.0)

    def test_corrupt_retries_means_one_attempt(self):
        for retries in (-1, "x", None):
            session = Mock()
            session.get.return_value = _response()
            self.assertEqual(
                fetch_json(session, "https://x", retries=retries),
                {"ok": True})
            self.assertEqual(session.get.call_count, 1)


    def test_infinite_retry_after_falls_back_to_backoff(self):
        from ucl.http_retry import _retry_after_seconds
        self.assertIsNone(_retry_after_seconds(
            _response(429, headers={"Retry-After": "inf"})))
        self.assertIsNone(_retry_after_seconds(
            _response(429, headers={"Retry-After": True})))


    def test_redirect_and_nonsense_status_are_not_payloads(self):
        for status in (302, 600, "500.0", "+503"):
            session = Mock()
            session.get.return_value = _response(
                200, payload={"error": "nope"})
            session.get.return_value.status_code = status
            # The mock only raises for int statuses >= 400;
            # a string/600 status must still not parse.
            session.get.return_value.raise_for_status.side_effect = None
            session.get.return_value.raise_for_status.return_value = None
            with patch("ucl.http_retry.sleep"):
                with self.assertRaises(
                        requests.HTTPError, msg=repr(status)):
                    fetch_json(
                        session,
                        "https://x.test/a?token=SECRETVAL",
                        retries=0)
            try:
                fetch_json(session, "https://x.test/a?token=SECRETVAL",
                           retries=0)
            except requests.HTTPError as exc:
                self.assertNotIn("SECRETVAL", str(exc))

    def test_retry_after_header_case_and_timeout_cap(self):
        session = Mock()
        session.get.side_effect = [
            _response(429, headers={"retry-after": "5"}),
            _response(),
        ]
        with patch("ucl.http_retry.sleep") as sleep:
            fetch_json(session, "https://x", timeout=10 ** 9)
        sleep.assert_called_once_with(5.0)
        self.assertEqual(
            session.get.call_args.kwargs["timeout"], 120)


if __name__ == "__main__":
    unittest.main()
