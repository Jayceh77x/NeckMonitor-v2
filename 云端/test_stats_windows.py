"""Offline regressions: python -m unittest test_stats_windows -v."""
import os
os.environ['DATABASE_URL'] = 'sqlite://'
os.environ['REDIS_URL'] = 'redis://127.0.0.1:1/0'

import unittest
from datetime import date, timedelta
from unittest.mock import Mock, patch
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.db import Base
from app.models import PostureEvent
from app.schemas import DailyReportData
from app.services import stats


class StatsWindowsTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.cache = patch.object(stats, 'get_redis', return_value=Mock(get_json=lambda _: None))
        self.cache.start()
        self.addCleanup(self.cache.stop)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.day = date(2026, 12, 2)
        self.start, self.end = stats.day_bounds(self.day)

    def add(self, ts, cls=2, bad=60, sid='aaaaaaaaaaaa', trigger=2):
        self.db.add(PostureEvent(device_id='offline', session_id=sid, ts=ts,
            posture_class=cls, bad_duration_s=bad, pitch=1000, roll=0,
            motion_var=0, battery=90, trigger=trigger))
        self.db.commit()

    def report(self, day=None):
        r = stats.get_daily_report(self.db, 'offline', day or self.day)
        self.assertEqual(sum(h['bad_s'] for h in r['hourly']), r['bad_s'])
        self.assertEqual(sum(h['total_s'] for h in r['hourly']), r['total_s'])
        return r

    def test_midnight_ten_seconds_and_carry(self):
        self.add(self.end - 10)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['total_s'], a['bad_s'], a['bad_ratio']), (10, 60, 6))
        self.assertEqual((b['total_s'], b['bad_s'], b['bad_ratio']), (50, 0, 0))
        self.assertEqual((a['event_count'], b['event_count']), (1, 0))

    def test_partial_bad_conserved_at_midnight(self):
        self.add(self.end - 10, bad=15)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['bad_s'], b['bad_s']), (15, 0))
        self.assertEqual(a['total_s'] + b['total_s'], 60)

    def test_normal_day_and_hour_boundary(self):
        self.add(self.start + 3590, bad=30)
        r = self.report()
        self.assertEqual((r['total_s'], r['bad_s'], r['bad_ratio']), (60, 30, .5))
        self.assertEqual([r['hourly'][h]['bad_s'] for h in (0, 1)], [30, 0])

    def test_session_spans_midnight(self):
        self.add(self.end - 120, bad=30)
        self.add(self.end + 120, cls=3, bad=0)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['total_s'], b['total_s']), (120, 120))
        self.assertEqual((a['bad_s'], b['bad_s']), (30, 0))

    def test_reused_session_after_long_silence_does_not_fill_missing_days(self):
        self.add(self.start - 86400 + 60)
        self.add(self.start + 86400 + 60)
        r = self.report()
        self.assertEqual((r['total_s'], r['bad_s'], r['session_cnt']), (0, 0, 0))

    def test_zero_wear(self):
        self.add(self.start + 60, cls=3, bad=60)
        r = self.report()
        self.assertEqual((r['total_s'], r['bad_s'], r['event_count'], r['session_cnt']), (0, 0, 0, 0))

    def test_close_reports_preserve_each_increment(self):
        self.add(self.start + 60)
        self.add(self.start + 70)
        r = self.report()
        self.assertEqual((r['total_s'], r['bad_s']), (60, 120))
        serialized = DailyReportData.model_validate(r).model_dump(mode="json")
        self.assertEqual((serialized['bad_ratio'], serialized['risk_level']), (2, 3))

    def test_open_session_has_no_assumed_tail_and_midnight_increment_still_counts(self):
        self.add(self.end - 120, cls=0, bad=0)
        self.add(self.end, bad=60)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['total_s'], a['bad_s']), (120, 0))
        self.assertEqual((b['total_s'], b['bad_s'], b['bad_ratio']), (0, 60, 0))
        self.assertEqual((b['hourly'][0]['bad_s'], b['hourly'][0]['bad_ratio']), (60, 0))

    def test_daily_baseline_does_not_extend_session_even_if_it_has_class_and_id(self):
        self.add(self.start)
        self.add(self.start + 120, cls=0, bad=0)
        self.add(self.start + 300, cls=2, trigger=3)
        r = self.report()
        self.assertEqual((r['total_s'], r['bad_s'], r['event_count']), (120, 60, 2))

    def test_close_reports_across_midnight_count_each_increment_once(self):
        self.add(self.end - 5, bad=90)
        self.add(self.end + 5, bad=22)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['bad_s'], b['bad_s']), (60, 22))
        self.assertEqual((a['event_count'], b['event_count']), (1, 1))

    def test_removal_stops_long_session_before_midnight(self):
        self.add(self.end - 140, cls=0, bad=0)
        self.add(self.end - 20, bad=60)
        self.add(self.end - 10, cls=3, bad=0)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['total_s'], a['bad_s']), (130, 60))
        self.assertEqual((b['total_s'], b['bad_s']), (0, 0))

    def test_removal_keeps_short_session_floor(self):
        self.add(self.end - 15, bad=60)
        self.add(self.end - 5, cls=3, bad=0)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['total_s'], b['total_s']), (15, 45))
        self.assertEqual((a['bad_s'], b['bad_s']), (60, 0))

if __name__ == '__main__':
    unittest.main()
