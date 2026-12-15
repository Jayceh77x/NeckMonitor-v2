"""Application scheduler regression for advice effect backfill."""
import os
import subprocess
import sys
import unittest


class MainBackfillTests(unittest.TestCase):
    def test_lifespan_invokes_due_backfill_without_advice_get(self):
        script = r'''
from unittest.mock import patch
from test_env import install_loopback_fallback, isolate_runtime

install_loopback_fallback()
sandbox = isolate_runtime()

from fastapi.testclient import TestClient
from app.main import app

with patch("app.main.backfill_all_due") as backfill:
    with TestClient(app):
        pass
backfill.assert_called()
'''
        env = dict(os.environ, PYTHONUTF8="1")
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True,
            encoding="utf-8", errors="replace", env=env, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()