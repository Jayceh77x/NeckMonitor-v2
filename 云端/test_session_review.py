"""Read-only review route backed by an isolated SQLite fixture."""

import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import session_review as review
from app.db import Base
from app.models import PostureEvent
from app.services.window_review import digest_window, query_events, verified_summary


class SessionReviewTests(unittest.TestCase):
    start = "2026-12-11T12:00:00"
    end = "2026-12-11T12:02:00"
    path = "/review/session"
    auth = ("review", "test-only-password")

    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        app = FastAPI()
        app.include_router(review.router)
        self.client = TestClient(app, base_url="https://testserver")
        self.addCleanup(self.client.close)
        self.patch(review, SessionLocal=lambda: Session(self.engine))
        self.patch(
            review.settings, session_review_enabled=True,
            session_review_password=SecretStr(self.auth[1]), session_review_device_ids="fixture",
        )

    def patch(self, target, **settings):
        active = patch.multiple(target, **settings)
        active.start()
        self.addCleanup(active.stop)

    def seed(self, *, device="fixture", seconds=0, trigger=2, posture=2, bad=13, fw="test"):
        with Session(self.engine) as db:
            db.add(PostureEvent(
                device_id=device, session_id="ABCDEF012345" if trigger != 3 else None,
                ts=review.parse_time(self.start) + seconds, posture_class=posture,
                pitch=3212, roll=-403, motion_var=42, bad_duration_s=bad, trigger=trigger,
                battery=255, fw_ver=fw, created_at=datetime(2026, 12, 11, 4, 0, 4),
            ))
            db.commit()

    def query(self, **params):
        return self.client.get(self.path, params={
            "device": "fixture", "start": self.start, "end": self.end, **params,
        }, auth=self.auth)

    def test_bounded_selection_reported_dots_and_sum(self):
        self.seed(fw="<tag>")
        self.seed(seconds=17, posture=3, bad=88, fw="0.2.0-bench")
        self.seed(seconds=32, trigger=3, posture=None, bad=99)
        self.seed(seconds=120, bad=999)
        self.seed(seconds=50, device="other", bad=777)
        response = self.query()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("3 条", response.text)
        self.assertIn("13 秒", response.text)
        self.assertIn("32.12°", response.text)
        self.assertIn("2026-12-11 12:00:04", response.text)
        self.assertEqual(response.text.count('<i style='), 4)
        self.assertIn("&lt;tag&gt;", response.text)
        self.assertNotIn("<tag>", response.text)
        self.assertNotIn(">999<", response.text)
        self.assertNotIn(">777<", response.text)

    def test_disabled_unprotected_and_unlisted_are_hidden(self):
        self.assertEqual(self.client.get(self.path).status_code, 401)
        self.assertEqual(self.client.get(self.path, auth=("review", "wrong")).status_code, 401)
        self.assertEqual(self.query(device="other").status_code, 404)
        self.assertEqual(self.client.get("http://testserver" + self.path, auth=self.auth).status_code, 404)
        self.patch(review.settings, session_review_enabled=False)
        self.assertEqual(self.query().status_code, 404)
        self.assertNotIn(self.path, self.client.get("/openapi.json").json()["paths"])

    def test_public_request_is_rejected_before_authentication(self):
        with patch.object(review, "authenticated") as auth:
            response = self.client.get("http://testserver" + self.path)
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("www-authenticate", response.headers)
        auth.assert_not_called()

    def test_unlisted_device_and_public_http_do_not_open_sql(self):
        with patch.object(review, "SessionLocal") as session_local:
            self.assertEqual(self.query(device="other").status_code, 404)
            response = self.client.get(
                "http://testserver" + self.path,
                params={"device": "fixture", "start": self.start, "end": self.end},
                auth=self.auth,
            )
            self.assertEqual(response.status_code, 404)
            session_local.assert_not_called()

    def test_empty_range_and_row_limits(self):
        self.assertEqual(self.query(end="2026-12-11T12:31:00").status_code, 422)
        self.assertIn("没有已存上报", self.query().text)
        self.seed()
        self.seed(seconds=1)
        self.patch(review, MAX_ROWS=1)
        response = self.query()
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("<table>", response.text)

    def test_exact_evidence_window_and_rule_fallback(self):
        self.seed(fw="1.2.7", bad=99)
        self.seed(fw="1.2.7", seconds=10, posture=0, bad=7)
        start, end = map(review.parse_time, (self.start, self.end))
        with Session(self.engine) as db:
            events = query_events(db, "fixture", start, end)
        digest = digest_window("fixture", start, end, events)
        summary = verified_summary(events, "1.2.7")
        self.assertEqual(summary, {"bad_increment_s": 60})
        with TemporaryDirectory() as directory:
            self.patch(review.settings, session_review_evidence_dir=directory)
            evidence = Path(directory, digest + ".json")
            report = {"digest": digest, "source": "operator_verified_device", "summary": summary}
            evidence.write_text(json.dumps({**report, "advice": {"status": "timeout"}}), encoding="utf-8")
            same = self.query()
            self.assertIn("契约不良增量和 60 秒", same.text)
            self.assertIn("模型建议暂不可用", same.text)
            self.assertNotIn("当前查询窗口的建议", self.query(end="2026-12-11T12:01:59").text)
            evidence.write_text(json.dumps({**report, "advice": {
                "status": "deepseek", "text": "把常用屏幕调到接近平视的位置。",
            }}), encoding="utf-8")
            self.assertIn("DeepSeek 建议", self.query().text)
            self.seed(fw="1.2.7", seconds=20)
            self.assertNotIn("当前查询窗口的建议", self.query().text)

    def test_device_summary_rejects_bench_missing_and_mock(self):
        start, end = map(review.parse_time, (self.start, self.end))
        for index, firmware in enumerate(("0.2.0-bench", None, "synthetic-fixture")):
            self.seed(seconds=index, device=f"fixture-{index}", fw=firmware)
            with Session(self.engine) as db:
                events = query_events(db, f"fixture-{index}", start, end)
            with self.assertRaisesRegex(ValueError, "bench/demo firmware"):
                verified_summary(events, firmware)


if __name__ == "__main__":
    unittest.main()
