"""No network: SQLite + fake Redis + injected DB failures."""
import os
os.environ['DATABASE_URL'] = 'sqlite://'
os.environ['REDIS_URL'] = 'redis://127.0.0.1:1/0'

import json
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch
from sqlalchemy.exc import IntegrityError
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from app.db import Base
from app.models import PostureEvent
from app.schemas import PostureProperties
from app.services import ingest, stats


class FakeRedis:
    def __init__(self, available=True):
        self.available = available
        self.queue = []
        self.keys = set()
        self.counted_bad = 0
        self.delete_pattern = Mock()

    def set_nx(self, key, ttl):
        if not self.available:
            return None
        if key in self.keys:
            return False
        self.keys.add(key)
        return True

    def lpop(self, key):
        return self.queue.pop(0) if self.queue else None

    def rpush(self, key, raw):
        if not self.available:
            return False
        self.queue.append(raw)
        return True

    def set(self, *args): pass
    def hget_all(self, *args): return {}
    def hset(self, *args): pass
    def expire(self, *args): pass
    def hincrby(self, key, field, value): self.counted_bad += value


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.redis = FakeRedis()
        self.failing = True
        owner = self
        class SwitchSession(Session):
            def flush(self, *args, **kwargs):
                if owner.failing:
                    raise RuntimeError('offline injected write failure')
                return super().flush(*args, **kwargs)
        self.factory = lambda: SwitchSession(bind=self.engine, expire_on_commit=False)
        for target, attr, value in [(ingest, 'get_redis', lambda: self.redis),
                                   (ingest, 'SessionLocal', self.factory),
                                   (ingest.settings, 'event_spool_path', str(Path(self.tmp.name) / 'events.jsonl'))]:
            p = patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.payload = dict(device_id='offline', ts=stats.day_bounds(stats.today_cst())[0] + 100,
                            session_id='aaaaaaaaaaaa', posture_class=2, bad_duration_s=15,
                            pitch=1000, roll=0, motion_var=0, battery=90, trigger=2)

    def enqueue(self, payload=None):
        payload = dict(payload or self.payload)
        device_id = payload.pop('device_id')
        with self.factory() as db:
            with self.assertRaises(RuntimeError):
                ingest.ingest_event(db, device_id, PostureProperties(**payload))

    def pending(self):
        return [json.loads(line) for p in Path(self.tmp.name).glob('*.jsonl*')
                for line in p.read_text(encoding='utf-8').splitlines()]

    def assert_restored(self, count):
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(PostureEvent)), count)
            with patch.object(stats, 'get_redis', return_value=Mock(get_json=lambda _: None)):
                r = stats.get_daily_report(db, 'offline', stats.today_cst())
                self.assertEqual(r['event_count'], count)
                self.assertEqual(r['bad_s'], 15 * count)
        self.assertEqual(self.redis.counted_bad, 15 * count)

    def test_spool_two_failed_replays_then_recovery_with_concurrent_append(self):
        self.redis.available = False
        self.enqueue()
        original = ingest._ingest_payload
        newer = {**self.payload, 'ts': self.payload['ts'] + 60}
        def append_during_replay(payload):
            t = Thread(target=ingest._spool_append, args=(newer,))
            t.start()
            t.join(timeout=2)
            self.assertFalse(t.is_alive())
            return original(payload)
        with patch.object(ingest, '_ingest_payload', side_effect=append_during_replay):
            self.assertEqual(ingest.drain_spool(), 0)
        self.assertEqual(len(self.pending()), 2)
        self.assertEqual(ingest.drain_spool(), 0)
        self.assertEqual(len(self.pending()), 2)
        self.failing = False
        self.redis.available = True
        self.assertEqual(ingest.drain_spool(), 1)
        self.assertEqual(ingest.drain_spool(), 1)
        self.assertEqual(ingest.drain_spool(), 0)
        self.assertEqual(self.pending(), [])
        self.assert_restored(2)

    def test_queue_two_failed_replays_then_recovery(self):
        self.enqueue()
        for _ in range(2):
            self.assertEqual(ingest.drain_event_queue(), 0)
            self.assertEqual(len(self.redis.queue), 1)
            self.assertEqual(self.pending(), [])
        self.failing = False
        self.assertEqual(ingest.drain_event_queue(), 1)
        self.assertEqual(ingest.drain_event_queue(), 0)
        # Duplicate replay must not increment session counters or daily statistics.
        ingest._spool_append(self.payload)
        self.assertEqual(ingest.drain_spool(), 1)
        self.assert_restored(1)
        self.redis.delete_pattern.assert_called_with('cache:report:daily:offline:*')

    def test_non_duplicate_integrity_error_is_retained(self):
        self.enqueue()
        class InvalidSession(Session):
            def flush(self, *args, **kwargs):
                raise IntegrityError('insert', {}, ValueError('not a duplicate'))
        with patch.object(ingest, 'SessionLocal', lambda: InvalidSession(bind=self.engine)):
            self.assertEqual(ingest.drain_event_queue(), 0)
        self.assertEqual(len(self.redis.queue), 1)
        self.failing = False
        self.assertEqual(ingest.drain_event_queue(), 1)
        self.assert_restored(1)

    def test_failed_queue_restore_falls_back_to_spool(self):
        self.enqueue()
        self.redis.available = False
        self.assertEqual(ingest.drain_event_queue(), 0)
        self.assertEqual(len(self.pending()), 1)
        self.assertEqual(self.redis.queue, [])
        self.failing = False
        self.redis.available = True
        self.assertEqual(ingest.drain_spool(), 1)
        self.assert_restored(1)

    def test_failed_snapshot_rewrite_keeps_original_and_new_append(self):
        ingest._spool_append(self.payload)
        with patch.object(ingest, '_spool_rewrite', side_effect=OSError('disk error')):
            with self.assertRaises(OSError):
                ingest.drain_spool()
        self.assertEqual(len(self.pending()), 1)
        self.failing = False
        self.assertEqual(ingest.drain_spool(), 1)
        self.assert_restored(1)

if __name__ == '__main__':
    unittest.main()
