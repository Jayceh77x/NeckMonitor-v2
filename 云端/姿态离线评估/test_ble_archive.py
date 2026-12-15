"""BLE archive validation and release-quality regressions."""
import math
import struct
import unittest
from unittest.mock import patch

from ble_archive import FRAME, verify_frames
from deploy.release_ble_archive import prepare


def csv_row(frame, *, invalid_csv_nan=True):
    values = list(frame[10:])
    if not frame[8] and invalid_csv_nan:
        values[:7] = [math.nan] * 7
    return [
        *map(str, frame[:9]),
        *(f"{value:.8f}" for value in values[:4]),
        *(f"{value:.8f}" for value in values[4:7]),
        f"{values[7]:.8f}",
        str(frame[9]),
    ]


class BleArchiveTests(unittest.TestCase):
    def frame(self, timestamp, angle_valid, angle_values):
        return (
            timestamp, 1, 2, 3, 4, 5, 6, 1, angle_valid, 1,
            *angle_values, 1.0,
        )

    def test_invalid_angles_accept_csv_nan_and_ignore_binary_angle_values(self):
        angles = (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0)
        frames = [
            self.frame(1_000_000, 0, angles),
            self.frame(1_050_000, 0, [math.nan] * 7),
            self.frame(1_100_000, 1, angles),
        ]
        binary = b"".join(FRAME.pack(*frame) for frame in frames)
        rows = [csv_row(frame) for frame in frames]
        verify_frames(binary, rows)

    def test_invalid_angle_flag_does_not_accept_finite_csv_angles(self):
        frame = self.frame(1_000_000, 0, (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0))
        with self.assertRaisesRegex(ValueError, "CSV row 2"):
            verify_frames(FRAME.pack(*frame), [csv_row(frame, invalid_csv_nan=False)])

    def test_release_rejects_failed_archive_quality_gate(self):
        archive = {
            "csv_sha256": "approved",
            "quality": {"publishable": False, "state": "partial", "drops": 1},
            "analysis": {
                "points": [
                    {"t": 0, "drop": 1, "continuous": 2},
                    {"t": 1, "drop": 1, "continuous": 2},
                ],
                "longest_conditional_s": 2,
                "observation_line_met": False,
            },
        }
        with patch("deploy.release_ble_archive.analyze_archive", return_value=archive):
            with self.assertRaisesRegex(ValueError, "quality"):
                prepare("unused.zip", [42, 121], "approved")


if __name__ == "__main__":
    unittest.main()