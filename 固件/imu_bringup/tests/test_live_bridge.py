"""Focused local bridge checks; fixtures and SQLite stay on D:."""
from datetime import datetime, timezone
from contextlib import closing
import importlib.util
import itertools
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("live_serial_bridge", TOOLS / "live_serial_bridge.py")
bridge_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge_module)


def report(ts=None):
    ts = int(time.time()) if ts is None else ts
    return {"services": [{"service_id": "posture", "event_time": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
             "properties": {"ts": ts, "session_id": "012345abcdef", "posture_class": 3,
             "bad_duration_s": 0, "pitch": 123, "roll": -42, "motion_var": 8,
             "battery": 255, "fw_ver": "0.2.0-bench", "trigger": 2, "ts_valid": 1}}]}


VALID_CSV = "50000000,0,100,16384,0,0,0,1,1,1.0,2.0,3.0,4.0,0.0,0.0,0.0,1.00000,1"
INVALID_CSV = "50000000,0,100,16384,0,0,0,0,0,nan,nan,nan,nan,nan,nan,nan,1.00000,1"


class BridgeTest(unittest.TestCase):
    def setUp(self):
        base = Path("D:/Espressif/local-integration/neckmonitor/tmp")
        base.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix="bridge-test-", dir=base)
        self.runtime = Path(self.temporary.name)
        self.database = self.runtime / "data/bench.db"
        self.database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute("CREATE TABLE posture_event (id INTEGER PRIMARY KEY, device_id TEXT, ts INTEGER, session_id TEXT, posture_class INTEGER, bad_duration_s INTEGER, pitch INTEGER, roll INTEGER, motion_var INTEGER, battery INTEGER, fw_ver TEXT, trigger_type INTEGER)")
            connection.commit()

    def tearDown(self):
        self.temporary.cleanup()

    def insert_item(self, item):
        row = bridge_module.matching_row.__globals__["expected_row"](item)
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute("INSERT INTO posture_event (" + ",".join(row) + ") VALUES (" + ",".join("?" for _ in row) + ")", list(row.values()))
            connection.commit()

    def test_quiet_restore_waits_for_fragmented_ack_without_reset(self):
        port = Mock()
        port.write.return_value = 2
        port.read.side_effect = [b"POWER DIAGNOSTICS=1\nPOWER DIAGNO", b"STICS=0; q=quiet\n"]
        port.open.side_effect = lambda: self.assertEqual((port.dtr, port.rts), (False, False))
        serial_module = SimpleNamespace(Serial=Mock(return_value=port), SerialException=OSError)
        with patch.dict(sys.modules, serial=serial_module), \
                patch.object(bridge_module.time, "monotonic", return_value=0):
            bridge_module.restore_quiet("FAKE_ONLY")
        self.assertEqual(port.port, "FAKE_ONLY")
        serial_module.Serial.assert_called_once_with(port=None, baudrate=115200, timeout=0.2, write_timeout=1)
        port.reset_input_buffer.assert_called_once()
        port.write.assert_called_once_with(b"q\n")
        port.flush.assert_called_once()
        port.close.assert_called_once()

    def test_quiet_restore_requires_ack_and_closes_port_on_timeout(self):
        port = Mock()
        port.write.return_value = 2
        port.read.return_value = b"POWER DIAGNOSTICS=1\n"
        serial_module = SimpleNamespace(Serial=Mock(return_value=port), SerialException=OSError)
        ticks = itertools.count(0, 0.25)
        with patch.dict(sys.modules, serial=serial_module), \
                patch.object(bridge_module.time, "monotonic", side_effect=lambda: next(ticks)), \
                patch.object(bridge_module.time, "sleep"):
            with self.assertRaisesRegex(TimeoutError, "firmware did not acknowledge"):
                bridge_module.restore_quiet("FAKE_ONLY", timeout=1)
        port.close.assert_called_once()

    def test_quiet_restore_retries_port_release_before_command(self):
        busy = Mock()
        busy.open.side_effect = OSError("Serial port is still closing")
        ready = Mock()
        ready.write.return_value = 2
        ready.read.return_value = b"POWER DIAGNOSTICS=0\n"
        serial_module = SimpleNamespace(Serial=Mock(side_effect=[busy, ready]), SerialException=OSError)
        ticks = itertools.count(0, 0.1)
        with patch.dict(sys.modules, serial=serial_module), \
                patch.object(bridge_module.time, "monotonic", side_effect=lambda: next(ticks)), \
                patch.object(bridge_module.time, "sleep"):
            bridge_module.restore_quiet("FAKE_ONLY")
        busy.write.assert_not_called()
        ready.write.assert_called_once_with(b"q\n")
        busy.close.assert_called_once()
        ready.close.assert_called_once()

    def test_quiet_only_cli_exits_without_starting_bridge_or_server(self):
        with patch.object(sys, "argv", ["live_serial_bridge.py", "--quiet-only", "--port", "FAKE_ONLY"]), \
                patch.object(bridge_module, "restore_quiet") as quiet, \
                patch.object(bridge_module, "Bridge") as bridge, \
                patch.object(bridge_module, "ThreadingHTTPServer") as server:
            self.assertEqual(bridge_module.main(), 0)
        quiet.assert_called_once_with("FAKE_ONLY", 115200)
        bridge.assert_not_called()
        server.assert_not_called()

    def test_csv_invalid_nan_is_safe_json_and_masks_angles(self):
        sample = bridge_module.parse_sample(INVALID_CSV)
        self.assertFalse(sample["angle_valid"])
        self.assertIsNone(sample["pitch_rel_deg"])
        self.assertIsNone(sample["roll_rel_deg"])
        json.dumps(sample, allow_nan=False)
        valid = bridge_module.parse_sample(VALID_CSV)
        self.assertEqual(valid["pitch_rel_deg"], 3)
        self.assertAlmostEqual(valid["az_g"], 0.999424)
        self.assertIsNone(bridge_module.parse_sample("uptime_us,ax_raw"))

    def test_report_requires_real_utc_and_integer_contract(self):
        payload = report()
        self.assertEqual(bridge_module.validate_report(payload)["report"]["properties"]["posture_class"], 3)
        payload["services"][0]["properties"]["ts"] += 1
        with self.assertRaises(ValueError):
            bridge_module.validate_report(payload)
        payload = report()
        payload["services"][0]["properties"]["pitch"] = True
        with self.assertRaises(ValueError):
            bridge_module.validate_report(payload)
        payload = report()
        payload["services"][0]["properties"]["ts_valid"] = 0
        with self.assertRaises(ValueError):
            bridge_module.validate_report(payload)

    def test_http_200_without_database_commit_never_counts_success(self):
        item = bridge_module.validate_report(report())
        with patch.object(bridge_module, "request_json", return_value={"http_status": 200}):
            with self.assertRaisesRegex(ValueError, "no exact SQLite row"):
                bridge_module.forward_verified(item, self.database, "http://127.0.0.1:8080", verify_seconds=0)

    def test_existing_exact_row_skips_post_and_conflict_refuses(self):
        item = bridge_module.validate_report(report())
        self.insert_item(item)
        with patch.object(bridge_module, "request_json") as post:
            row, action = bridge_module.forward_verified(item, self.database, "http://127.0.0.1:8080")
            self.assertEqual(action, "skipped_existing_exact_row")
            self.assertEqual(row["pitch"], 123)
            post.assert_not_called()
            item["report"]["properties"]["pitch"] = 456
            with self.assertRaisesRegex(ValueError, "conflicts"):
                bridge_module.forward_verified(item, self.database, "http://127.0.0.1:8080")
            post.assert_not_called()

    def test_callback_commit_verified(self):
        item = bridge_module.validate_report(report())
        with patch.object(bridge_module, "request_json", side_effect=lambda *args: self.insert_item(item)):
            row, action = bridge_module.forward_verified(item, self.database, "http://127.0.0.1:8080", verify_seconds=0)
        self.assertEqual(action, "forwarded_and_database_verified")
        self.assertEqual(row["motion_var"], 8)

    def test_fifo_report_ignored_and_pending_recovers_without_changing_ts(self):
        bridge = bridge_module.Bridge(runtime=self.runtime)
        payload = report()
        text = "\x1b[0;32mI telemetry: REPORT_JSON " + json.dumps(payload) + "\x1b[0m"
        bridge.receive_line(text)
        self.assertEqual(len(bridge.queue), 0)
        bridge.awaiting_report = True
        bridge.request_mono = time.monotonic()
        bridge.last_request_unix = time.time()
        bridge.receive_line(text)
        self.assertEqual(len(bridge.queue), 1)
        restarted = bridge_module.Bridge(runtime=self.runtime)
        self.assertEqual(len(restarted.queue), 1)
        self.assertEqual(restarted.queue[0]["report"]["properties"]["ts"], payload["services"][0]["properties"]["ts"])
        self.assertEqual(restarted.queue[0]["source"], "recovered_pending")
        self.assertFalse(restarted.awaiting_report)

    def test_stale_or_latest_invalid_sample_masks_previous_angles(self):
        bridge = bridge_module.Bridge(runtime=self.runtime)
        bridge.state["serial"]["connected"] = True
        bridge.receive_line(VALID_CSV)
        self.assertTrue(bridge.status()["sample"]["angle_valid"])
        bridge.sample_mono -= 3
        self.assertFalse(bridge.status()["sample"]["angle_valid"])
        self.assertIsNone(bridge.status()["sample"]["pitch_rel_deg"])
        bridge.receive_line(INVALID_CSV)
        state = bridge.status()
        self.assertFalse(state["sample"]["angle_valid"])
        json.dumps(state, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
