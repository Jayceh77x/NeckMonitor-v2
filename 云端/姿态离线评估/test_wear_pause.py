import unittest

from wear_pause import motion_review_intervals, pause_replay


def frame(roll, acceleration):
    return dict(zip(("ax_raw", "ay_raw", "az_raw"), acceleration),
                calibrated=1, angle_valid=1, acc_usable=1, roll_rel_deg=roll, pitch_rel_deg=0)


class WearPauseTests(unittest.TestCase):
    def test_causal_prefix_and_deep_posture(self):
        straight = frame(90, (0, 16000, 0))
        deep = frame(13, (0, 14500, 6500))
        frames = [straight] * 50 + [deep] * 100
        clocks = [i * 50000 for i in range(len(frames))]
        result, pauses = pause_replay(frames, clocks, [[2, 41]])
        prefix, _ = pause_replay(frames[:120], clocks[:120], [[2, 41]])
        self.assertEqual(prefix, result[:120])
        self.assertFalse(pauses)
        self.assertEqual(result[-1]["state"], "observed")

    def test_extreme_can_also_be_a_deep_posture_and_no_auto_resume(self):
        straight = frame(90, (0, 16000, 0))
        ambiguous = frame(5, (0, 1000, 16000))
        frames = [straight] * 50 + [ambiguous] * 80 + [straight] * 120
        clocks = [i * 50000 for i in range(len(frames))]
        output, pauses = pause_replay(frames, clocks, [[2, 41]])
        self.assertEqual(pauses[0]["reason"], "extreme_roll_and_gravity_change")
        self.assertEqual(output[-1]["state"], "unknown")
        recalibrated, _ = pause_replay(frames, clocks, [[2, 41], [142, 181]])
        self.assertEqual(recalibrated[-1]["state"], "below_threshold")
        self.assertEqual(recalibrated[:141], output[:141])

    def test_gap_latches_pause(self):
        frames = [frame(90, (0, 16000, 0))] * 120
        clocks = [i * 50000 + (150000 if i >= 75 else 0) for i in range(len(frames))]
        result, pauses = pause_replay(frames, clocks, [[2, 41]])
        self.assertEqual(pauses[0]["reason"], "angle_or_sample_gap")
        self.assertEqual(result[-1]["state"], "unknown")

    def test_motion_marks_require_sustained_rotation_and_close_causally(self):
        still = dict(frame(90, (0, 16000, 0)), gx_dps=0, gy_dps=0, gz_dps=0)
        bent = dict(still, roll_rel_deg=45)
        moving = dict(bent, gy_dps=60)
        quiet = [still] * 50 + [bent] * 250
        clocks = [i * 50_000 for i in range(len(quiet))]
        self.assertEqual(motion_review_intervals(quiet, clocks), [])
        frames = quiet[:130] + [moving] * 3 + quiet[133:140] + [moving] * 12 + quiet[152:]
        self.assertEqual(motion_review_intervals(frames, clocks), [(clocks[143], clocks[157])])
        self.assertEqual(motion_review_intervals(frames[:148], clocks[:148]), [(clocks[143], clocks[147])])
