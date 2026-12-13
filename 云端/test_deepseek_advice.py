"""Isolated regressions for the established advice endpoint."""

import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import advice as advice_api
from app.config import settings
from app.db import Base, get_db
from app.models import PostureEvent
from app.services import advice, stats
from test_env import install_loopback_fallback


class DeepSeekAdviceTest(unittest.TestCase):
    def setUp(self):
        install_loopback_fallback()
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)

        def test_db():
            with Session(self.engine) as db:
                yield db

        app = FastAPI()
        app.include_router(advice_api.router)
        app.dependency_overrides[get_db] = test_db
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

        cache = patch.object(stats, "get_redis", return_value=Mock(get_json=lambda _: None))
        cache.start()
        self.addCleanup(cache.stop)
        configured = patch.multiple(
            settings, posture_ai_mode="deepseek", deepseek_advice_device_ids="eligible, absent",
            deepseek_api_key=SecretStr("test-only"), deepseek_model="deepseek-flash",
        )
        configured.start()
        self.addCleanup(configured.stop)

    def insert(self, ident):
        start, _ = stats.day_bounds(stats.today_cst())
        with Session(self.engine) as db:
            db.add(PostureEvent(
                device_id=ident, session_id="0123456789AB", ts=start + 60,
                posture_class=2, bad_duration_s=15, pitch=1000, roll=0,
                motion_var=0, battery=90, trigger=2,
            ))
            db.commit()

    def get_advice(self, ident):
        response = self.client.get("/api/v1/advice", params={"device_id": ident})
        self.assertEqual(response.status_code, 200)
        envelope = response.json()
        self.assertEqual(envelope["code"], 0)
        return envelope["data"]

    def test_valid_new_advice_uses_two_aggregate_values_and_reuses_daily_result(self):
        self.insert("eligible")
        with patch.object(advice, "choose_advice", return_value={
            "status": "deepseek", "text": advice.DEEPSEEK_ACTIONS["vary_posture"],
        }) as provider:
            result = self.get_advice("eligible")
            second = self.get_advice("eligible")
            self.assertEqual(result["advice_id"], second["advice_id"])
        provider.assert_called_once_with(
            {"monitored_seconds": 60, "bad_posture_seconds": 15},
            advice.DEEPSEEK_ACTIONS, key="test-only", model="deepseek-flash",
        )
        self.assertEqual(result["level"], stats.risk_level_of(.25))
        self.assertIn("25%", result["content"])
        self.assertIn("DeepSeek 建议", result["content"])

    def test_empty_and_unlisted_data_do_not_call_provider(self):
        self.insert("unlisted")
        with patch.object(advice, "choose_advice") as provider:
            self.assertEqual(self.get_advice("absent")["content"], advice.NO_MONITORING_ADVICE)
            self.assertNotIn("DeepSeek", self.get_advice("unlisted")["content"])
        provider.assert_not_called()

    def test_provider_failure_keeps_rule_and_labels_source(self):
        self.insert("eligible")
        with patch.object(advice, "choose_advice", return_value={"status": "timeout"}):
            result = self.get_advice("eligible")
        self.assertIn("25%", result["content"])
        self.assertIn("DeepSeek 建议暂不可用", result["content"])

    def test_default_off_keeps_rule_only(self):
        self.insert("eligible")
        with patch.object(settings, "posture_ai_mode", "off"), patch.object(
            advice, "choose_advice",
        ) as provider:
            self.assertNotIn("DeepSeek", self.get_advice("eligible")["content"])
        provider.assert_not_called()


if __name__ == "__main__":
    unittest.main()
