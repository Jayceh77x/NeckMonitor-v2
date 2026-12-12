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

    def add(self, ts, cls=2, bad=60, sid='aaaaaaaaaaaa'):
        self.db.add(PostureEvent(device_id='offline', session_id=sid, ts=ts,
            posture_class=cls, bad_duration_s=bad, pitch=1000, roll=0,
            motion_var=0, battery=90, trigger=2))
        self.db.commit()

    def report(self, day=None):
        r = stats.get_daily_report(self.db, 'offline', day or self.day)
        self.assertEqual(sum(h['bad_s'] for h in r['hourly']), r['bad_s'])
        self.assertEqual(sum(h['total_s'] for h in r['hourly']), r['total_s'])
        self.assertTrue(all(h['bad_s'] <= h['total_s'] for h in r['hourly']))
        return r

    def test_midnight_ten_seconds_and_carry(self):
        self.add(self.end - 10)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['total_s'], a['bad_s'], a['bad_ratio']), (10, 10, 1))
        self.assertEqual((b['total_s'], b['bad_s'], b['bad_ratio']), (50, 50, 1))
        self.assertEqual((a['event_count'], b['event_count']), (1, 0))

    def test_partial_bad_conserved_at_midnight(self):
        self.add(self.end - 10, bad=15)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['bad_s'], b['bad_s']), (2, 13))
        self.assertEqual(a['total_s'] + b['total_s'], 60)

    def test_normal_day_and_hour_boundary(self):
        self.add(self.start + 3590, bad=30)
        r = self.report()
        self.assertEqual((r['total_s'], r['bad_s'], r['bad_ratio']), (60, 30, .5))
        self.assertEqual([r['hourly'][h]['bad_s'] for h in (0, 1)], [5, 25])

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

    def test_overlapping_reports_close_previous_window(self):
        self.add(self.start + 60)
        self.add(self.start + 70)
        r = self.report()
        self.assertEqual((r['total_s'], r['bad_s']), (70, 70))

if __name__ == '__main__':
    unittest.main()
