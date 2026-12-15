"""Offline regressions: python -m unittest test_stats_windows -v."""
import os
os.environ['DATABASE_URL'] = 'sqlite://'
os.environ['REDIS_URL'] = 'redis://127.0.0.1:1/0'

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, current_thread
from unittest.mock import patch
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from app.db import Base
from app.models import Advice, DailyStat, PostureEvent
from app.schemas import DailyReportData
from app.services import advice, stats


def _measure_session_query(extra_events):
    engine = create_engine('sqlite://')
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            start, end = stats.day_bounds(date(2026, 12, 2))
            first = start - 86400 + 60
            successor = end + 60

            def row(ts, cls=0):
                return PostureEvent(
                    device_id='offline', session_id='aaaaaaaaaaaa', ts=ts,
                    posture_class=cls, bad_duration_s=0, pitch=1000, roll=0,
                    motion_var=0, battery=90, trigger=2,
                )

            rows = [row(first - 60 * (extra_events - index)) for index in range(extra_events)]
            rows.extend((row(first), row(successor, cls=3)))
            rows.extend(row(successor + 60 * (index + 1)) for index in range(extra_events))
            db.add_all(rows)
            db.commit()
            statements = []

            def capture(_conn, _cursor, statement, _params, _context, _many):
                statements.append(statement)

            work = [0]

            def progress():
                work[0] += 100
                return 0

            raw = db.connection().connection.driver_connection
            event.listen(engine, 'before_cursor_execute', capture)
            raw.set_progress_handler(progress, 100)
            try:
                report = stats.get_daily_report(db, 'offline', date(2026, 12, 2))
            finally:
                raw.set_progress_handler(None, 100)
                event.remove(engine, 'before_cursor_execute', capture)
            result = {key: report[key] for key in ('total_s', 'bad_s', 'event_count', 'session_cnt')}
            return result, work[0], statements[-1]
    finally:
        engine.dispose()


class StatsWindowsTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.day = date(2026, 12, 2)
        self.start, self.end = stats.day_bounds(self.day)

    def add(self, ts, cls=2, bad=60, sid='aaaaaaaaaaaa', trigger=2, pitch=1000, ident='offline'):
        self.db.add(PostureEvent(device_id=ident, session_id=sid, ts=ts,
            posture_class=cls, bad_duration_s=bad, pitch=pitch, roll=0,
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

    def test_same_session_across_days_keeps_full_coverage_without_removal(self):
        self.add(self.start - 86400 + 60)
        self.add(self.start + 86400 + 60)
        r = self.report()
        self.assertEqual((r['total_s'], r['bad_s'], r['session_cnt']), (86400, 0, 1))
        self.assertEqual(r['event_count'], 0)
        self.assertFalse(stats.is_observed_day(r))

    def test_session_query_result_and_sql_work_ignore_irrelevant_history(self):
        small_result, small_work, small_sql = _measure_session_query(20)
        large_result, large_work, _ = _measure_session_query(1200)
        expected = {'total_s': 86400, 'bad_s': 0, 'event_count': 0, 'session_cnt': 1}
        self.assertEqual(small_result, expected)
        self.assertEqual(large_result, expected)
        self.assertIn('posture_event', small_sql.lower())
        self.assertLess(
            large_work, small_work * 2 + 1000,
            f'history-dependent SQL work: small={small_work}, large={large_work}',
        )

    def test_six_hour_threshold_is_independent_of_redis_ttl(self):
        for sid, delta, offset in [('000000000001', 21599, 1), ('000000000002', 21600, 2),
                                   ('000000000003', 21601, 3)]:
            self.add(self.start + offset, sid=sid)
            self.add(self.start + offset + delta, sid=sid)
        with patch.object(stats.settings, 'session_ttl_s', 1):
            r = self.report()
        self.assertEqual((r['total_s'], r['session_cnt']), (21599 + 21600 + 21601, 3))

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
        self.assertFalse(stats.report_is_comparable(r))

    def test_open_session_has_no_assumed_tail_and_midnight_increment_still_counts(self):
        self.add(self.end - 120, cls=0, bad=0)
        self.add(self.end, bad=60)
        a, b = self.report(), self.report(self.day + timedelta(days=1))
        self.assertEqual((a['total_s'], a['bad_s']), (120, 0))
        self.assertEqual((b['total_s'], b['bad_s'], b['bad_ratio']), (0, 60, 0))
        self.assertEqual((b['hourly'][0]['bad_s'], b['hourly'][0]['bad_ratio']), (60, 0))
        self.assertEqual(advice._rule(b), (advice.INCOMPARABLE_ADVICE, 0))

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

    def test_invalid_report_cannot_reuse_old_recommendation_or_call_model(self):
        self.add(self.start + 60, bad=60)
        stale_advice = Advice(
            device_id="offline", advice_text="保持得很好", level=0,
            created_at=datetime.fromtimestamp(self.start, timezone.utc).replace(tzinfo=None),
        )
        self.db.add(stale_advice)
        self.db.commit()
        self.add(self.start + 70, bad=60)
        with patch.object(stats, 'today_cst', return_value=self.day):
            with patch.object(advice, 'choose_advice') as model:
                result = advice._get_or_issue_advice(self.db, 'offline', use_deepseek=True)
        self.assertEqual(result['advice_id'], stale_advice.id)
        self.assertEqual(result['content'], advice.INCOMPARABLE_ADVICE)
        model.assert_not_called()

    def test_event_increment_limit_and_risk_threshold_use_unrounded_ratio(self):
        for offset, inc in enumerate((59, 60, 61), start=1):
            self.add(self.start + offset, bad=inc)
        self.assertEqual(self.report()['bad_s'], 179)
        for threshold, total_s, bad_s, level in (
            (.15, 20001, 3000, 0),
            (.30, 20001, 6000, 1),
            (.50, 20001, 10000, 2),
        ):
            with self.subTest(threshold=threshold):
                raw = stats._empty_report('offline', self.day)
                raw['bad_s'] = bad_s
                raw['hourly'][0]['total_s'] = total_s
                raw['hourly'][0]['bad_s'] = bad_s
                result = stats._finish_report(raw)
                self.assertEqual((result['bad_ratio'], result['risk_level']), (threshold, level))

    def add_day(self, offset, monitored=120, bad=30):
        ts = self.start + offset * 86400
        sid = f'{ts:012x}'
        self.add(ts + 10, bad=bad, sid=sid)
        self.add(ts + 10 + monitored, cls=0, bad=0, sid=sid)

    def test_partial_today_and_missing_days_do_not_create_improvement(self):
        for offset in range(-6, 0):
            self.add_day(offset)
        with patch.object(stats, 'today_cst', return_value=self.day):
            result = stats.get_trend(self.db, 'offline', 7)
            self.assertEqual(result['baseline'], {'bad_total_s_mean': 30., 'bad_total_s_std': 0.})
            self.assertEqual(result['trend'], 'stable')
            self.add_day(0, bad=0)
            self.assertEqual(stats.get_trend(self.db, 'offline', 7)['trend'], 'stable')
            ts, _ = stats.day_bounds(self.day - timedelta(days=2))
            self.db.query(PostureEvent).filter(PostureEvent.ts == ts + 130).delete()
            self.db.commit()
            self.assertEqual(stats.get_trend(self.db, 'offline', 7)['trend'], 'stable')

    def test_trend_compares_completed_days_and_normalizes_coverage(self):
        for offset in range(-6, -3):
            self.add_day(offset, monitored=120, bad=30)
        for offset in range(-3, 0):
            self.add_day(offset, monitored=240, bad=60)
        with patch.object(stats, 'today_cst', return_value=self.day):
            self.assertEqual(stats.get_trend(self.db, 'offline', 7)['trend'], 'stable')
            for sample in self.db.scalars(select(PostureEvent).where(
                PostureEvent.ts >= self.start - 3 * 86400, PostureEvent.posture_class == 2,
            )):
                sample.bad_duration_s = 20
            self.db.commit()
            self.assertEqual(stats.get_trend(self.db, 'offline', 7)['trend'], 'improving')

    def test_sample_average_stays_arithmetic_and_single_point_is_excluded_from_baseline(self):
        for offset in range(-3, 0):
            self.add_day(offset)
        single_day = self.day - timedelta(days=4)
        single_start, _ = stats.day_bounds(single_day)
        self.add(single_start, bad=60, pitch=8000, sid='012345abcdef')
        report = self.report(single_day)
        self.assertEqual(report['avg_pitch'], 8000.)
        self.assertFalse(stats.is_observed_day(report))
        self.assertEqual(stats.get_personal_baseline(self.db, 'offline', self.day), (1000., 30.))

    def test_effect_waits_for_day_seven_to_end_and_requires_comparable_weeks(self):
        for offset in range(-7, 8):
            if offset:
                self.add_day(offset, bad=40 if offset < 0 else 20)
        self.db.add(Advice(
            device_id='offline', advice_text='示例建议',
            created_at=datetime.fromtimestamp(self.start + 3600, timezone.utc).replace(tzinfo=None),
        ))
        self.db.commit()
        row = self.db.scalar(select(Advice))
        advice._backfill_due(self.db, 'offline', self.day + timedelta(days=7))
        self.assertIsNone(row.effect_pct)
        advice._backfill_due(self.db, 'offline', self.day + timedelta(days=8))
        self.assertEqual(row.effect_pct, 50)
        late_day = self.day + timedelta(days=1)
        late_start, _ = stats.day_bounds(late_day)
        late_end_sample = self.db.scalar(select(PostureEvent).where(PostureEvent.ts == late_start + 130))
        late_end_sample.ts += 30
        self.db.commit()
        self.assertIsNone(advice._evaluate_effect(
            self.db, 'offline', self.day, self.day + timedelta(days=8),
        ))

    def test_effect_with_zero_baseline_has_no_defined_percentage(self):
        for offset in range(-7, 8):
            if offset:
                self.add_day(offset, bad=0 if offset < 0 else 20)
        self.assertIsNone(advice._evaluate_effect(
            self.db, 'offline', self.day, self.day + timedelta(days=8),
        ))

    def test_backfill_all_due_covers_multiple_devices_without_get(self):
        for ident in ('offline', 'second-device'):
            for offset in range(-7, 8):
                if offset:
                    ts = self.start + offset * 86400
                    sid = f'{ts:012x}'
                    self.add(ts + 10, bad=40 if offset < 0 else 20, sid=sid, ident=ident)
                    self.add(ts + 130, cls=0, bad=0, sid=sid, ident=ident)
            self.db.add(Advice(
                device_id=ident, advice_text='示例建议',
                created_at=datetime.fromtimestamp(self.start + 3600, timezone.utc).replace(tzinfo=None),
            ))
        self.db.commit()
        backfill = getattr(advice, 'backfill_all_due', lambda *args: None)
        backfill(self.db, self.day + timedelta(days=8))
        rows = self.db.scalars(select(Advice).order_by(Advice.device_id)).all()
        self.assertEqual([row.effect_pct for row in rows], [50, 50])

    def test_group_and_trend_each_use_one_event_query(self):
        for index in range(10):
            self.add(self.start + index, ident=f'dev-{index}', bad=15)
        self.add(self.start - 1, ident='carry-only')
        self.add(self.start, ident='baseline', cls=None, sid=None, trigger=3)
        self.add(self.start, ident='problem', bad=60)
        self.add(self.start + 10, ident='problem', bad=60)
        statements = []
        def count(_conn, _cursor, statement, _params, _context, _many):
            statements.append(statement)
        event.listen(self.engine, 'before_cursor_execute', count)
        try:
            with patch.object(stats, 'today_cst', return_value=self.day):
                self.assertEqual(len(stats.get_trend(self.db, 'offline', 90)['points']), 90)
                self.assertEqual(len(statements), 1)
                reports = {r['device_id']: r for r in stats.get_group_reports(self.db, self.day)}
                self.assertEqual(len(statements), 2)
        finally:
            event.remove(self.engine, 'before_cursor_execute', count)
        self.assertEqual(len(reports), 12)
        self.assertEqual(reports['dev-0']['bad_ratio'], .25)
        self.assertEqual(reports['baseline']['event_count'], 0)
        self.assertFalse(stats.report_is_comparable(reports['problem']))
        self.assertNotIn('carry-only', reports)

    def test_old_request_cannot_replace_report_after_concurrent_insert(self):
        with TemporaryDirectory() as tmp:
            engine = create_engine(f"sqlite:///{Path(tmp, 'concurrent.db').as_posix()}")
            self.addCleanup(engine.dispose)
            with engine.begin() as conn:
                conn.exec_driver_sql('PRAGMA journal_mode=WAL')
                Base.metadata.create_all(conn)

            def insert(ts, bad):
                with Session(engine) as db:
                    db.add(PostureEvent(
                        device_id='offline', session_id='aaaaaaaaaaaa', ts=ts, posture_class=2,
                        bad_duration_s=bad, pitch=1000, roll=0, motion_var=0, battery=90, trigger=2,
                    ))
                    db.commit()

            def read():
                with Session(engine) as db:
                    return stats.get_daily_report(db, 'offline', self.day)

            insert(self.start + 60, 15)
            query_finished, release_old = Event(), Event()
            finish = stats._finish_report

            def pause_old(report):
                if current_thread().name.startswith('old-report'):
                    query_finished.set()
                    if not release_old.wait(5):
                        raise TimeoutError('old report test did not resume')
                return finish(report)

            try:
                with ThreadPoolExecutor(max_workers=1, thread_name_prefix='old-report') as pool:
                    with patch.object(stats, '_finish_report', side_effect=pause_old):
                        old = pool.submit(read)
                        try:
                            self.assertTrue(query_finished.wait(5))
                            insert(self.start + 80, 20)
                            self.assertEqual(read()['bad_s'], 35)
                        finally:
                            release_old.set()
                        self.assertEqual(old.result(timeout=5)['bad_s'], 15)
                        self.assertEqual(read()['bad_s'], 35)
                        with Session(engine) as db:
                            self.assertIsNone(db.scalar(select(DailyStat)))
            finally:
                engine.dispose()

if __name__ == '__main__':
    unittest.main()
