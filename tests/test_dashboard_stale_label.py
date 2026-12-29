"""The stale-data banner names sources in plain English.

Coverage scopes are internal keys (``league:uefa.champions``,
``team:359``); showing them raw tells a reader nothing. The banner
must translate them and give the last-updated date.
"""

import pathlib
import unittest

INDEX = pathlib.Path(__file__).resolve().parents[1] / "docs" / "index.html"


class StaleLabelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")

    def test_league_scope_is_named_for_readers(self):
        self.assertIn("Non-Premier-League injury data", self.html)

    def test_team_scope_is_named_for_readers(self):
        self.assertIn("Injury data for one Premier League club", self.html)

    def test_raw_scope_is_not_shown(self):
        self.assertNotIn('Injury source \\"" + scope', self.html)

    def test_last_updated_date_is_shown(self):
        self.assertIn('" (last updated " + at.toLocaleDateString()', self.html)


if __name__ == "__main__":
    unittest.main()
