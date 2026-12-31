import sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ucl.injury_health import (fotmob_cooldown_until, injury_health,
    is_block_error, record_fotmob_block)
from ucl.scout import injury_flag
from ucl.store import Store

class HealthTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path(tempfile.mkdtemp()) / "t.db")
    def tearDown(self): self.store.close()
    def test_block_cooldown_respected_and_expires(self):
        now = datetime(2026,12,15,tzinfo=timezone.utc)
        self.assertTrue(is_block_error(Exception("403 TURNSTILE_SILENT")))
        record_fotmob_block(self.store, Exception("403"), now=now)
        self.assertIsNotNone(fotmob_cooldown_until(self.store, now+timedelta(hours=1)))
        self.assertIsNone(fotmob_cooldown_until(self.store, now+timedelta(hours=73)))
    def test_stale_league_alerts_despite_fresh_fpl(self):
        now = datetime(2026,12,15,tzinfo=timezone.utc)
        self.store.set_injury_coverage("league:uefa.champions","fotmob","2026-11-30T00:00:00+00:00")
        self.store.set_injury_coverage("team:1","fpl",now.isoformat())
        h = injury_health(self.store, now=now)
        self.assertEqual(h["status"],"critical")
        self.assertTrue(any("API_FOOTBALL_KEY" in a for a in h["alerts"]))
    def test_plan_error_alert_does_not_ask_for_key_again(self):
        now = datetime(2026,12,17,tzinfo=timezone.utc)
        self.store.set_injury_coverage("league:uefa.champions","api-football","2026-11-29T16:03:51+00:00")
        self.store.set_meta("injuries_api_football_date_probe","plan_error")
        h = injury_health(self.store, now=now)
        self.assertTrue(any("free plan refused" in a for a in h["alerts"]))
        self.assertFalse(any("add a free API-Football key" in a for a in h["alerts"]))
    def test_played_since_clears_stale_out(self):
        self.store.conn.execute("INSERT INTO players (espn_id,name,team_id) VALUES ('1','Test Player','9')")
        self.store.upsert_injuries([{"athlete_id":"1","status":"OUT","detail":"Knee — expected return Late January 2027"}], "uefa.champions", source="fotmob", updated="2026-11-30T00:00:00+00:00")
        self.assertEqual(injury_flag(self.store,"1")["status"],"OUT")
        for i,d in enumerate(["2026-12-02","2026-12-09"]):
            self.store.conn.execute("INSERT INTO player_match_starts (espn_id,match_id,date,starter) VALUES ('1',?,?,1)",(str(i),d))
        self.store.conn.commit()
        self.assertIsNone(injury_flag(self.store,"1"))

class CorruptCoverageTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path(tempfile.mkdtemp()) / "t.db")
    def tearDown(self): self.store.close()
    def test_future_coverage_is_critical_not_fresh(self):
        now = datetime(2026,12,31,tzinfo=timezone.utc)
        self.store.set_injury_coverage(
            "league:uefa.champions","api-football",
            "2999-01-01T00:00:00+00:00")
        h = injury_health(self.store, now=now)
        self.assertEqual(h["status"],"critical")
        self.assertEqual(h["sources"][0]["status"],"critical")
    def test_missing_then_valid_coverage_same_source(self):
        now = datetime(2026,12,31,tzinfo=timezone.utc)
        self.store.set_injury_coverage("team:1","fpl",None)
        self.store.set_injury_coverage(
            "team:2","fpl","2026-12-31T00:00:00+00:00")
        h = injury_health(self.store, now=now)
        fpl = [s for s in h["sources"] if s["source"]=="fpl"][0]
        self.assertEqual(fpl["status"],"ok")
    def test_block_error_needs_a_real_status_code(self):
        self.assertFalse(is_block_error(Exception("1403 players fetched")))
        self.assertFalse(is_block_error(Exception("Challenge Cup failed")))
        self.assertTrue(is_block_error(Exception("HTTP 403 from FotMob")))
    def test_duplicate_injury_rows_do_not_crash_refresh(self):
        self.store.upsert_injuries(
            [{"athlete_id":"9","status":"DOUBT"},
             {"athlete_id":"9","status":"OUT"}],
            "uefa.champions", source="fotmob")
        rows = self.store.injuries_for_player("9")
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["status"],"OUT")
    def test_future_coverage_does_not_hide_other_sources(self):
        self.store.set_injury_coverage(
            "league:uefa.champions","api-football",
            "2999-01-01T00:00:00+00:00")
        self.store.upsert_injuries(
            [{"athlete_id":"9","status":"OUT"}],
            "uefa.champions", source="fotmob")
        self.assertEqual(len(self.store.injuries_for_player("9")),1)

    def test_negated_block_markers_are_not_a_block(self):
        self.assertFalse(is_block_error(
            Exception("FotMob not forbidden, 200 ok")))
        self.assertFalse(is_block_error(
            Exception("no bot challenge encountered")))
    def test_stale_scope_not_hidden_by_fresh_same_source(self):
        now = datetime(2026,12,31,tzinfo=timezone.utc)
        self.store.set_injury_coverage(
            "league:uefa.champions","api",now.isoformat())
        self.store.set_injury_coverage(
            "league:other","api",
            (now-timedelta(days=30)).isoformat())
        h = injury_health(self.store, now=now)
        self.assertEqual(h["status"],"critical")
        self.assertEqual(len(h["sources"]),2)

if __name__=="__main__": unittest.main()
