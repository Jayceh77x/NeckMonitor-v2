import tempfile
import unittest
from pathlib import Path

from acceptance import assess, intervals, read_labels


class AcceptanceTest(unittest.TestCase):
    def test_confirmation_stop_and_nonwear_accounting(self):
        runs = [
            {"start": 1_000_000, "confirmed": 3_000_000, "end": 6_000_000, "stop_observed": True},
            {"start": 8_500_000, "confirmed": 10_500_000, "end": 11_000_000, "stop_observed": False},
        ]
        labels = [
            {"line": 2, "start": 2_000_000, "end": 5_000_000, "state": "low_head"},
            {"line": 3, "start": 7_000_000, "end": 8_000_000, "state": "low_head"},
            {"line": 4, "start": 8_000_000, "end": 12_000_000, "state": "not_worn"},
        ]
        result = assess(labels, runs, [(0, 11_000_000)])
        first, second = result["low_head_labels"]
        self.assertEqual(first["candidate_start_error_s"], -1)
        self.assertEqual(first["confirmation_error_s"], 1)
        self.assertEqual(first["stop_error_s"], 1)
        self.assertEqual(second["status"], "missed")
        self.assertEqual(result["unmatched_detected_episodes"], [2])
        self.assertEqual(result["nonwear"], {
            "labeled_s": 4, "analyzable_s": 3, "false_counted_s": 2.5,
            "false_counted_after_confirmation_s": .5,
        })

    def test_gap_censors_stop_and_does_not_count_missing_time(self):
        points = [
            {"state": "observed", "continuous": 2.0},
            {"state": "observed", "continuous": 2.05},
            {"state": "unknown", "continuous": None},
        ]
        runs, supported = intervals(points, [2_000_000, 2_050_000, 2_400_000])
        self.assertEqual(supported, [(2_000_000, 2_050_000)])
        output = assess([{"line": 2, "start": 0, "end": 2_200_000, "state": "low_head"}], runs, supported)
        self.assertIsNone(output["low_head_labels"][0]["stop_error_s"])
        self.assertEqual(output["detected_episodes"][0]["end_s"], 2.05)

    def test_label_reader_rejects_invalid_overlap(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "labels.csv"
            path.write_text(
                "start_s,end_s,state,note\n0,3,low_head,test\n2,4,not_worn,test\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "label line 3"):
                read_labels(path, 5_000_000)


if __name__ == "__main__":
    unittest.main()
