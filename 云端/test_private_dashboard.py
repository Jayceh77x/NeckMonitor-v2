"""Private evidence bridge regressions using an in-process fake upstream."""
import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from starlette.datastructures import QueryParams


class EmptyCursor:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, *args):
        return None

    def fetchall(self):
        return []


class EmptyRemote:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self):
        return EmptyCursor()

    def close(self):
        return None


class FakeLocalAI:
    def __init__(self, *args, **kwargs):
        pass


class Reply:
    def __init__(self, body):
        self.body = body
        self.status = 200
        self.headers = {"Content-Type": "text/html"}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit=-1):
        return self.body if limit < 0 else self.body[:limit]


class Opener:
    def __init__(self, reply):
        self.reply = reply

    def open(self, request, timeout):
        return self.reply


class PrivateDashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        credentials = root / "credentials"
        credentials.mkdir()
        (root / "state").mkdir()
        (credentials / "review").write_bytes(b"fixture-password")
        (credentials / "mysql.json").write_text(json.dumps({"user": "fixture", "password": "fixture"}))
        cls.env = patch.dict(os.environ, {
            "STATE_DIRECTORY": str(root / "state"),
            "CREDENTIALS_DIRECTORY": str(credentials),
            "NECKMON_DASHBOARD_DEVICE": "neck-001",
        })
        cls.env.start()
        with patch("app.local_ai.make_app", return_value=FastAPI()), patch(
            "app.services.local_ai.LocalAI", FakeLocalAI,
        ), patch("pymysql.connect", return_value=EmptyRemote()), patch(
            "fastapi.staticfiles.StaticFiles", return_value=object(),
        ):
            cls.module = importlib.import_module("deploy.private_dashboard")

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.tmp.cleanup()

    def request(self):
        return type("Request", (), {
            "query_params": QueryParams("device=neck-001&start=1"),
            "headers": {"authorization": "Basic fixture"},
        })()

    def fetch(self, size):
        with patch.object(self.module, "build_opener", return_value=Opener(Reply(b"x" * size))):
            return self.module.existing_evidence(self.request())

    def test_exact_limit_is_returned_whole(self):
        response = self.fetch(750_000)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.body), 750_000)

    def test_over_limit_is_rejected_instead_of_truncated(self):
        response = self.fetch(750_001)
        self.assertEqual(response.status_code, 502)
        self.assertNotEqual(response.body, b"x" * 750_000)


if __name__ == "__main__":
    unittest.main()