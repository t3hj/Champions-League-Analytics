"""Tests for the dashboard export (offline, seeded cache)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from test_project import _seed
from ucl.export import build_payload, export_payload
from ucl.store import Store


class TestExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.store = Store(self.tmp.name)
        _seed(self.store)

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
        with tempfile.TemporaryDirectory() as tmpdir:
            output = Path(tmpdir) / "data.json"
            path, payload = export_payload(self.store, output)
            self.assertTrue(path.exists())
            loaded = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(loaded["table"][0]["team"], "Real Madrid")
            self.assertEqual(len(loaded["watch"]), 2)


if __name__ == "__main__":
    unittest.main()
