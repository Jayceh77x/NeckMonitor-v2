"""Synthetic end-to-end checks for the local comparison CLI."""
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from unittest.mock import patch

from offline_comparison import review_scope
from replay import COLUMNS


def write_session(path, offset):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for i in range(301):
            roll = 90 if i < 120 else (55 if i < 200 else 0)
            accel = (0, 0, 0, 16384) if i < 200 else (1, 16384, 0, 0)
            _, x, y, z = accel
            writer.writerow([i * 50_000 + offset, x, y, z, offset, 0, 0, 1, 1, 0,
                             roll, 0, roll, 0, 0, 0, 1, 1])


class OfflineComparisonTests(unittest.TestCase):
    def test_real_adapter_requires_matching_preview_and_sends_only_aggregate(self):
        aggregate = {"scope": "anomaly", "duration_s": 3, "A_counted_s": 3,
                     "B_counted_s": 0, "B_unknown_s": 3}
        cache = {}
        with patch("offline_comparison.choose_advice", return_value={
            "status": "deepseek", "text": "先确认设备仍在佩戴，再解释持续的大角度偏移。",
        }) as provider:
            preview = review_scope(aggregate, "fixture-fingerprint", cache, "deepseek")
            review_scope(aggregate, "fixture-fingerprint", cache, "deepseek", "wrong")
            provider.assert_not_called()
            result = review_scope(aggregate, "fixture-fingerprint", cache, "deepseek",
                                  preview["fingerprint"])
            provider.assert_called_once()
            self.assertEqual(provider.call_args.args[0], aggregate)
            self.assertEqual(result["action"], "check_wear")
            self.assertTrue(review_scope(aggregate, "fixture-fingerprint", cache, "deepseek",
                                         preview["fingerprint"])["cache_hit"])
            provider.assert_called_once()

    def test_recording_group_cannot_cross_train_and_verify(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for index in (1, 2):
                write_session(base / f"same-recording-{index}.csv", index)
            manifest = base / "manifest.json"
            manifest.write_text(json.dumps([
                {
                    "source": "same-recording-1.csv", "recording_group": "recording-A",
                    "partition": "train", "source_kind": "synthetic_fixture",
                },
                {
                    "source": "same-recording-2.csv", "recording_group": "recording-A",
                    "partition": "verify", "source_kind": "synthetic_fixture",
                },
            ]), encoding="utf-8")
            rejected = subprocess.run([
                sys.executable, str(Path(__file__).with_name("offline_comparison.py")),
                str(manifest), str(base / "out"), "--mock",
            ], text=True, capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("Recording group", rejected.stderr)

    def test_import_fixture_label_metrics_holdout_and_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for index in (1, 2):
                write_session(base / f"s{index}.csv", index)
            (base / "labels.csv").write_text(
                "start_s,end_s,state,note\n6,10,low_head,fixture\n10,15,not_worn,fixture\n",
                encoding="utf-8",
            )
            manifest = base / "manifest.json"
            manifest.write_text(json.dumps([
                {"source": "s1.csv", "anchor_lines": [2, 41], "labels": "labels.csv", "partition": "train", "source_kind": "synthetic_fixture"},
                {"source": "s2.csv", "anchor_lines": [2, 41], "labels": "labels.csv", "partition": "verify", "source_kind": "synthetic_fixture"},
            ]), encoding="utf-8")
            command = [sys.executable, str(Path(__file__).with_name("offline_comparison.py")),
                       str(manifest), str(base / "out"), "--mock"]
            subprocess.run(command, check=True, capture_output=True)
            report_file = base / "out" / "report.json"
            report = json.loads(report_file.read_text(encoding="utf-8"))
            self.assertEqual(report["sessions"][0]["C"]["status"], "mock_structured")
            self.assertFalse(report["sessions"][0]["C"]["cache_hit"])
            self.assertGreater(report["sessions"][0]["A"]["metrics"]["overcount_s"], 0)
            self.assertGreaterEqual(report["sessions"][0]["B"]["metrics"]["missed_low_head_s"], 0)
            split = report["personalization"]
            self.assertTrue(set(split["train_sha256"]).isdisjoint(split["verify_sha256"]))
            self.assertIn("metrics", split["held_out"][0]["selected"])
            trace = json.loads((base / "out" / "timeline.json").read_text(encoding="utf-8"))
            self.assertEqual(len(trace[0]["A"]), 301)
            self.assertEqual(len(trace[0]["windows"][0]["axes"]), 6)
            subprocess.run(command, check=True, capture_output=True)
            self.assertTrue(json.loads(report_file.read_text(encoding="utf-8"))["sessions"][0]["C"]["cache_hit"])

            synthetic_cache = json.loads((base / "out" / "model-cache.json").read_text(encoding="utf-8"))
            self.assertEqual(synthetic_cache["mode"], "mock_structured")
            self.assertGreaterEqual(len(synthetic_cache["entries"]), 4)
            session = report["sessions"][0]
            self.assertEqual(session["C"]["outbound_candidate"]["B_counted_s"], session["B"]["counted_s"])
            self.assertTrue(session["C"]["anomaly_reviews"])
            preview_path = base / "preview"
            subprocess.run([*command[:-2], str(preview_path), "--deepseek"], check=True, capture_output=True)
            preview = json.loads((preview_path / "report.json").read_text(encoding="utf-8"))["sessions"][0]["C"]
            self.assertEqual(preview["status"], "awaiting_exact_approval")
            self.assertNotIn("fingerprint", preview["outbound_candidate"])
            wrong_mode = subprocess.run(command[:-1], text=True, capture_output=True)
            self.assertIn("Model cache mode differs", wrong_mode.stderr)
            offline_command = [*command[:-2], str(base / "offline")]
            subprocess.run(offline_command, check=True, capture_output=True)
            offline = json.loads((base / "offline" / "model-cache.json").read_text(encoding="utf-8"))
            self.assertEqual(offline, {"mode": "disabled_offline", "entries": {}})
            offline_session = json.loads((base / "offline" / "report.json").read_text(
                encoding="utf-8"))["sessions"][0]
            self.assertIsNone(offline_session["C"]["annotations"][0]["review_mark"])
            marker = session["C"]["annotations"][0]["review_mark"]
            self.assertEqual(marker, "wear_uncertain")
            self.assertEqual(session["C"]["mark_stats"][marker]["count"], 1)
            self.assertEqual(trace[0]["C"], session["C"]["annotations"])
            self.assertEqual(session["A"], offline_session["A"])
            self.assertEqual(session["B"], offline_session["B"])
            shadow_dir = base / "shadow"
            subprocess.run([*command[:-2], str(shadow_dir), "--motion-shadow"], check=True, capture_output=True)
            shadow_session = json.loads((shadow_dir / "report.json").read_text(
                encoding="utf-8"))["sessions"][0]
            self.assertEqual(shadow_session["D_motion_shadow"]["time_track"], "B")
            self.assertEqual(shadow_session["D_motion_shadow"]["marked_s"], 0)
            for track in ("A", "B", "C"):
                self.assertEqual(shadow_session[track], offline_session[track])

            manifest.write_text(json.dumps([{"source": "s1.csv"}]), encoding="utf-8")
            rejected = subprocess.run(command, text=True, capture_output=True)
            self.assertIn("--mock requires", rejected.stderr)
            fixture = {"source": "s1.csv", "source_kind": "synthetic_fixture"}
            manifest.write_text(json.dumps([fixture, fixture]), encoding="utf-8")
            duplicate = subprocess.run(command, text=True, capture_output=True)
            self.assertNotEqual(duplicate.returncode, 0)
            self.assertIn("Duplicate recording", duplicate.stderr)


if __name__ == "__main__":
    unittest.main()
