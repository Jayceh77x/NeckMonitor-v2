"""Offline integration invariants for the ESP-IDF telemetry translation unit."""
from pathlib import Path
import unittest


class ReliabilitySourceTests(unittest.TestCase):
    def test_removal_cancel_requires_fresh_upright_sample(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "main/telemetry.c").read_text(encoding="utf-8")
        self.assertIn("wear.last_us >= 0 && !wear.state && !wear.candidate", source)

    def test_scheduler_delay_does_not_invalidate_active_sample_window(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "main/telemetry.c").read_text(encoding="utf-8")
        self.assertIn("bool window_valid = features_snapshot", source)
        self.assertIn("wearing && snapshot.last_us > wear.last_us", source)

    def test_nonzero_posture_counts_as_renewed_wear(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "main/telemetry.c").read_text(encoding="utf-8")
        self.assertIn("wear.last_us >= 0 && (wear.state || wear.candidate)", source)
        self.assertIn("fresh_neutral || fresh_nonzero", source)

    def test_restore_invalidates_boot_relative_clocks(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "main/telemetry.c").read_text(encoding="utf-8")
        self.assertIn("wear_restore_boot_timing(&wear, &removal_us);", source)

    def test_imu_recovery_and_lost_ip_integration(self):
        root = Path(__file__).resolve().parents[1]
        main = (root / "main/main.c").read_text(encoding="utf-8")
        network = (root / "main/network.c").read_text(encoding="utf-8")
        self.assertIn('#include "imu_recovery.h"', main)
        self.assertIn("imu_recovery_stalled", main)
        self.assertIn("IMU FAULT", main)
        lost = network.index("IP_EVENT_STA_LOST_IP")
        branch_end = network.index("\n    }\n}", lost)
        self.assertIn("xEventGroupSetBits(state, CONNECT_REQUEST)", network[lost:branch_end])

    def test_uncalibrated_mqtt_uses_contract_fallback_and_degraded_json(self):
        root = Path(__file__).resolve().parents[1]
        network = (root / "main/network.c").read_text(encoding="utf-8")
        iotda = (root / "main/iotda.c").read_text(encoding="utf-8")
        telemetry = (root / "main/telemetry.c").read_text(encoding="utf-8")
        self.assertIn("if (!mqtt_started && now >= mqtt_retry_at)", network)
        self.assertIn("1970010100", iotda)
        self.assertIn("features_json_status", telemetry)
        self.assertIn("manual_sync_step", telemetry)
        self.assertNotIn("unix_s > last_event_s", telemetry)


if __name__ == "__main__":
    unittest.main()