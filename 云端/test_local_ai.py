import asyncio
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.local_ai import DEMO_DEVICE, import_events, make_app, seed_demo
from app.services.local_ai import LocalAI, candidates
from app.services.stats import CST, day_bounds


class TestLocalAI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.instant = datetime(2026, 12, 13, 22, 10, tzinfo=CST)
        self.now = int(self.instant.timestamp())
        self.source = root / "samples.sqlite3"
        seed_demo(self.source, self.now)
        self.service = LocalAI(self.source, root / "cache.sqlite3", "simulate", {DEMO_DEVICE})
        self.start, self.end = day_bounds(self.instant.date())
        self.rows = self.service.rows(DEMO_DEVICE, self.start, self.end)
        self.lo = self.rows[0]["ts"]
        self.hi = self.rows[-1]["ts"] + 1

    def test_api_manual_and_pure_get(self):
        if sys.platform == "win32":
            from test_env import _NoPipePolicy

            original = asyncio.get_event_loop_policy()
            self.addCleanup(asyncio.set_event_loop_policy, original)
            asyncio.set_event_loop_policy(_NoPipePolicy())
        before_source = self.source.read_bytes()
        before_cache = self.service.store.read_bytes()
        device = DEMO_DEVICE
        prefix = f"/api/local/ai/{device}"
        with TestClient(make_app(self.service), base_url="http://localhost") as client:
            self.assertEqual(client.get(prefix + "/reports").json()["data"], {"reports": [], "model_mode": "simulate"})
            self.assertEqual(client.get(prefix + "/baseline").status_code, 200)
            self.assertEqual(client.get("/api/v1/report/daily", params={"device_id": device}).status_code, 200)
            self.assertEqual(client.get("/api/v1/report/trend", params={"device_id": device}).status_code, 200)
            self.assertEqual(client.get(f"/api/v1/device/{device}/status").status_code, 200)
            self.assertEqual(client.get("/api/v1/group/overview").status_code, 200)
            self.assertEqual(before_cache, self.service.store.read_bytes())
            payload = {"kind": "session", "start_ts": self.lo, "end_ts": self.hi}
            path = prefix + "/analyze"
            self.assertEqual(client.post(path, json=payload).status_code, 403)
            self.assertEqual(client.post(path, json=payload, headers={
                "X-Local-AI": "1", "Origin": "https://example.org",
            }).status_code, 403)
            headers = {"X-Local-AI": "1", "Origin": "http://localhost:5175"}
            report = client.post(path, json=payload, headers=headers).json()["data"]
            self.assertEqual(report["status"], "simulated")
            self.assertEqual(report["summary"]["wear_s"], 39 * 60)
            self.assertEqual(client.post(path, json=payload, headers=headers).json()["data"], report)
        self.assertEqual(before_source, self.source.read_bytes())

    def test_triggers_and_quotas(self):
        wore = self.rows[:31]
        self.assertIn(("session", self.lo, wore[-1]["ts"] + 1, "wear-1"),
                      list(candidates(wore, wore[-1]["ts"])))
        first_anomaly = self.rows[3]["ts"]
        self.assertFalse(any(kind == "anomaly" for kind, *_ in candidates(self.rows[:4], first_anomaly)))
        second_anomaly = self.rows[9]["ts"]
        self.assertIn(("anomaly", second_anomaly - 120, second_anomaly + 1, str(second_anomaly)),
                      list(candidates(self.rows[:10], second_anomaly)))
        self.assertFalse(any(kind == "session" for kind, *_ in candidates(self.rows, self.hi + 118)))
        self.assertIn(("session", self.lo, self.hi, "completed"), list(candidates(self.rows, self.hi + 119)))

        for offset in range(3):
            report = self.service.analyze(DEMO_DEVICE, "anomaly", self.lo + offset, self.hi,
                                          self.now, trigger=str(offset))
            self.assertEqual(report["status"], "simulated" if offset < 2 else "limited")
        for offset in range(29):
            report = self.service.analyze(DEMO_DEVICE, "session", self.lo + offset, self.hi,
                                          self.now, trigger=str(offset))
            self.assertEqual(report["status"], "simulated" if offset < 28 else "limited")
        self.assertEqual(len(self.service.reports(DEMO_DEVICE, self.now)), 30)
        next_day = self.now + 7200
        self.assertEqual(self.service.analyze(DEMO_DEVICE, "session", self.lo + 28, self.hi,
                                             next_day, trigger="28")["status"], "simulated")

    def test_22_hour_and_weekly(self):
        self.service.tick(self.now - 660)
        self.assertFalse(any(row["kind"] == "daily" for row in self.service.reports(DEMO_DEVICE, self.now)))
        self.service.tick(self.now)
        self.service.tick(self.now + 1)
        daily = [row for row in self.service.reports(DEMO_DEVICE, self.now) if row["kind"] == "daily"]
        self.assertEqual(len(daily), 1)
        self.assertEqual(daily[0]["end_ts"], self.start + 22 * 3600)
        current = self.instant.date()
        output = self.service.baseline(DEMO_DEVICE, current, current - timedelta(days=6))
        self.assertEqual(output["baseline"]["days"], 7)
        self.assertEqual(output["trend"]["status"], "ready")
        self.assertLess(output["trend"]["delta_bad_ratio"], 0)
        self.assertEqual(self.service.baseline(DEMO_DEVICE, current, current)["trend"]["status"], "insufficient_data")

    def test_concurrent_calls_and_fallback(self):
        entered, release = threading.Event(), threading.Event()
        model_call_count = 0

        def model(*args, **kwargs):
            nonlocal model_call_count
            model_call_count += 1
            entered.set()
            release.wait(5)
            return {"status": "timeout"}

        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("UPDATE posture_event SET fw_ver='0.3.0-wear'")
        self.service.mode = "deepseek"
        self.service.verified_firmware = ["0.3.0-wear"]
        self.service.model = model
        args = (DEMO_DEVICE, "session", self.lo, self.hi, self.now)
        with patch.dict(os.environ, {"LOCAL_AI_DEEPSEEK_KEY": "fixture-key"}):
            blocked = self.service.analyze(*args, trigger="completed")
            self.assertEqual(blocked["status"], "fallback")
            self.assertFalse(blocked["model_requested"])
            with ThreadPoolExecutor() as threads:
                original = threads.submit(self.service.analyze, *args)
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.service.analyze(*args)["status"], "pending")
                self.service.automatic_model = True
                reused = self.service.analyze(*args, trigger="wear-1")
                self.assertEqual(reused["status"], "pending")
                self.assertEqual(reused["source"], "automatic")
                self.assertFalse(reused["model_requested"])
                release.set()
                self.assertEqual(original.result()["model_status"], "timeout")
            self.assertEqual(self.service.analyze(*args)["status"], "fallback")
            self.assertEqual(self.service.analyze(*args, trigger="wear-1")["model_status"], "timeout")
        self.assertEqual(model_call_count, 1)

    def test_overlapping_anomaly_interval_marks_actual_trigger(self):
        rows = []
        for offset, posture in ((0, 0), (20, 1), (40, 0), (60, 2), (80, 0), (100, 1)):
            row = dict(self.rows[0], ts=self.lo + offset, posture_class=posture,
                       bad_duration_s=10 if posture else 0)
            rows.append(row)
        triggers = list(candidates(rows, self.lo + 110))
        self.assertEqual([int(marker) for _, _, _, marker in triggers], [self.lo + 60, self.lo + 100])
        for kind, start, end, marker in triggers:
            manual = self.service.analyze(DEMO_DEVICE, kind, start, end, self.now, rows=rows)
            automatic = self.service.analyze(DEMO_DEVICE, kind, start, end, self.now, trigger=marker, rows=rows)
            self.assertEqual(manual["review"]["anomaly_ts"], self.lo + 20)
            self.assertEqual(automatic["review"]["anomaly_ts"], int(marker))
            self.assertNotEqual(automatic["id"], manual["id"])

    def test_real_model_has_combined_daily_cap(self):
        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(self.source)) as db, db:
            db.execute("UPDATE posture_event SET fw_ver='0.3.0-wear'")
        self.service.mode = "deepseek"
        self.service.verified_firmware = ["0.3.0-wear"]
        self.service.automatic_model = True
        self.service.model = lambda *args, **kwargs: {"status": "timeout"}
        with patch.dict(os.environ, {"LOCAL_AI_DEEPSEEK_KEY": "fixture-key"}):
            for offset in range(31):
                automatic = str(offset) if offset % 2 else None
                report = self.service.analyze(DEMO_DEVICE, "session", self.lo + offset, self.hi,
                                              self.now, trigger=automatic)
                self.assertEqual(report["model_status"], "timeout" if offset < 30 else "model_quota")
                self.assertEqual(report["status"], "fallback")
            next_day = self.now + 7200
            renewed = self.service.analyze(DEMO_DEVICE, "session", self.lo + 30, self.hi, next_day)
            self.assertEqual(renewed["model_status"], "timeout")

    def test_fast_rewear_and_no_startup_backfill(self):
        reworn = dict(self.rows[0], ts=self.hi + 59, session_id="reworn")
        recent = [*self.rows, reworn]
        self.assertFalse(any(trigger == "completed" for *_, trigger in candidates(recent, self.hi + 130)))
        self.service.automatic_after_ts = self.now
        self.service.tick(self.now)
        self.assertEqual(self.service.reports(DEMO_DEVICE, self.now), [])

    def test_window_summary_keeps_adjacent_context(self):
        rows = [
            dict(self.rows[0], ts=self.lo + offset, posture_class=0, bad_duration_s=0)
            for offset in (0, 60, 120, 180)
        ]
        report = self.service.analyze(
            DEMO_DEVICE, "session", self.lo + 30, self.lo + 150, self.now, rows=rows,
        )
        self.assertEqual(report["summary"]["wear_s"], 120)
        self.assertEqual(report["summary"]["event_count"], 2)

    def test_report_identity_refreshes_boundary_metrics_and_mode(self):
        rows = [
            dict(self.rows[0], ts=self.lo + offset, posture_class=0, bad_duration_s=0)
            for offset in (-30, 30, 90)
        ]
        args = (DEMO_DEVICE, "session", self.lo, self.lo + 60, self.now)
        first = self.service.analyze(*args, rows=rows[1:2])
        filled = self.service.analyze(*args, rows=rows)
        self.assertEqual(first["summary"]["wear_s"], 0)
        self.assertEqual(filled["summary"]["wear_s"], 60)
        self.assertNotEqual(first["id"], filled["id"])
        self.assertEqual(filled["status"], "simulated")
        self.service.mode = "off"
        off = self.service.analyze(*args, rows=rows)
        self.assertEqual(off["status"], "fallback")
        self.assertNotEqual(filled["id"], off["id"])

    def test_source_revision_refreshes_evidence_but_reuses_model_result(self):
        rows = [
            dict(self.rows[0], ts=self.lo, posture_class=0, bad_duration_s=0),
            dict(self.rows[0], ts=self.lo + 10, posture_class=2, bad_duration_s=11),
            dict(self.rows[0], ts=self.lo + 30, posture_class=0, bad_duration_s=0),
        ]
        revised = [dict(row) for row in rows]
        revised[1]["ts"] = self.lo + 20
        for row in rows + revised:
            row["fw_ver"] = "0.4.2"
        self.service.mode = "deepseek"
        self.service.verified_firmware = ["0.4.2"]
        with patch.dict(os.environ, {"LOCAL_AI_DEEPSEEK_KEY": "offline"}):
            with patch.object(self.service, "model", return_value={"status": "deepseek", "text": "offline"}) as model:
                args = (DEMO_DEVICE, "anomaly", self.lo, self.lo + 31, self.now)
                first = self.service.analyze(*args, rows=rows)
                second = self.service.analyze(*args, rows=revised)
                model.assert_called_once()
        self.assertEqual(first["review"]["anomaly_ts"], self.lo + 10)
        self.assertEqual(second["review"]["anomaly_ts"], self.lo + 20)
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(second["status"], "deepseek")
        self.assertTrue(first["model_requested"])
        self.assertFalse(second["model_requested"])

    def test_long_gap_without_removal_completes_previous_segment(self):
        rows = [
            dict(self.rows[0], ts=self.lo + offset, posture_class=0, bad_duration_s=0)
            for offset in range(0, 301, 60)
        ]
        generated = list(candidates(rows, self.lo + 421))
        self.assertIn(("session", self.lo, self.lo + 301, "completed"), generated)

    def test_status_uses_actual_latest_snapshot_and_unknown_connectivity(self):
        old_ts = self.now - 31 * 86400
        export = self.source.with_name("old.csv")
        target = self.source.with_name("old.sqlite3")
        export.write_text(
            "device_id,session_id,ts,posture_class,bad_duration_s,pitch,roll,motion_var,battery,fw_ver,trigger_type\n"
            f"preview-old,old-session,{old_ts},0,0,100,0,0,77,0.4.3,1\n",
            encoding="utf-8",
        )
        import_events(target, export, {"preview-old"})
        service = LocalAI(target, target.with_suffix(".results.sqlite3"), "off", {"preview-old"})
        if sys.platform == "win32":
            from test_env import _NoPipePolicy

            original = asyncio.get_event_loop_policy()
            self.addCleanup(asyncio.set_event_loop_policy, original)
            asyncio.set_event_loop_policy(_NoPipePolicy())
        with TestClient(make_app(service), base_url="http://localhost") as client:
            data = client.get("/api/v1/device/preview-old/status").json()["data"]
        self.assertIsNone(data["online"])
        self.assertEqual(data["latest_ts"], old_ts)
        self.assertEqual(data["fw_ver"], "0.4.3")

    def test_import_explicit_csv_and_refuse_overwrite(self):
        export = self.source.with_suffix(".csv")
        target = self.source.with_name("imported.sqlite3")
        export.write_text(
            "device_id,session_id,ts,posture_class,bad_duration_s,pitch,roll,motion_var,battery,fw_ver,trigger_type\n"
            f"preview-1,w1,{self.lo},2,12,3500,-100,10,60,0.3.0-wear,1\n",
            encoding="utf-8",
        )
        import_events(target, export, {"preview-1"})
        with self.assertRaises(FileExistsError):
            import_events(target, export, {"preview-1"})
        service = LocalAI(target, target.with_suffix(".results.sqlite3"), "off", {"preview-1"})
        report = service.analyze("preview-1", "anomaly", self.lo, self.hi, self.now)
        self.assertEqual(report["summary"]["bad_s"], 12)
        self.assertEqual(report["review"]["anomaly_ts"], self.lo)


if __name__ == "__main__":
    unittest.main()
