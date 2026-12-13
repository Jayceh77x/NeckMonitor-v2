"""Synthetic row mapping tests. No hardware, GUI, or network activity."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import capture_pose
from capture_sequence import CSV_HEADER, build_report
from capture_wear_repeat import WearRepeat


class WearCaptureTests(unittest.TestCase):
    def test_exactly_one_usb_device_or_explicit_port(self):
        board = SimpleNamespace(vid=0x303A, pid=0x1001, device="COM5")
        parser = SimpleNamespace(error=lambda message: self.fail(message))
        with patch.object(capture_pose.list_ports, "comports", return_value=[board]):
            self.assertEqual(capture_pose.select_port(parser, None), "COM5")
        with patch.object(capture_pose.list_ports, "comports", return_value=[board, board]):
            self.assertEqual(capture_pose.select_port(parser, "COM8"), "COM8")
            with self.assertRaisesRegex(AssertionError, "Connect one XIAO"):
                capture_pose.select_port(parser, None)

    def test_short_recording_header_and_nonoverlapping_rows(self):
        self.assertEqual(len(CSV_HEADER.split(",")), 18)
        stamps = [2000000, 2050000, 2100000, 2150000]
        cues = [("平视", stamps[0]), ("轻度低头", stamps[2])]
        report = build_report(stamps, cues, [], "", False, 4)
        self.assertIn("CSV 2–3 行", report)
        self.assertIn("CSV 4–5 行", report)
        self.assertIn("20.00 Hz", report)
        self.assertIn("提前结束", report)

    def test_marker_maps_to_next_received_frame(self):
        recorder = WearRepeat.__new__(WearRepeat)
        recorder.started_at = 0
        recorder.samples = []
        recorder.stage_pending = False
        recorder.stages = []
        recorder.cue_pending = "平视"
        recorder.capture_time = None
        recorder.observed = []
        recorder.observed_pending = []
        recorder.observation_kind = "旁人现场观察"
        data = ",0,100,16384,0,0,0,1,1,1.0,2.0,3.0,4.0,0,0,0,1.0,1"
        recorder.read_line("2000000" + data)
        recorder.cue_pending = "恢复平视"
        recorder.observed_pending.append(("恢复平视", "开始", .03))
        recorder.read_line("non-CSV status message")
        recorder.read_line("2050000" + data)
        recorder.read_line("2100000" + data)
        with tempfile.TemporaryDirectory() as folder:
            recorder.folder = Path(folder)
            recorder.write_timeline([stamp for stamp, _ in recorder.samples])
            timeline = (recorder.folder / "动作时间表.txt").read_text(encoding="utf-8")
        self.assertIn("CSV 2–2 行", timeline)
        self.assertIn("CSV 3–4 行", timeline)
        self.assertIn("CSV 第 3 行", timeline)


if __name__ == "__main__":
    unittest.main()
