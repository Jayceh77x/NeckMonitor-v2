"""No network: SQLite + fake Redis + injected DB failures."""
import os
os.environ['DATABASE_URL'] = 'sqlite://'
os.environ['REDIS_URL'] = 'redis://127.0.0.1:1/0'

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch
from sqlalchemy.exc import IntegrityError
from sqlalchemy import URL, create_engine, select, func
from sqlalchemy.orm import Session
from app.db import Base
from app.models import Device, PostureEvent
from app.schemas import PostureProperties
from app.services import ingest, stats


class FakeRedis:
    def __init__(self, available=True):
        self.available = available
        self.queue = []
        self.online_ts = -1
        self.session_ts = -1
        self.session = {}

    def queue_head(self, key):
        return self.queue[0] if self.available and self.queue else None

    def ack_queue_head(self, key, raw):
        if self.queue_head(key) != raw:
            return False
        self.queue.pop(0)
        return True

    def update_device_state(self, device_id, ts, online_ttl, session_ttl, mode, session_id, bad_s, started_at):
        if not self.available:
            return
        self.online_ts = max(self.online_ts, ts)
        if mode == "baseline" or self.session_ts >= ts:
            return
        self.session_ts = ts
        self.session = {} if mode == "closed" else dict(
            session_id=session_id, bad_s=bad_s, started_at=started_at,
        )


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "events.sqlite3"
        self.engine = create_engine(URL.create("sqlite", database=str(self.db_path)))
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
        self.factory = lambda: SwitchSession(bind=self.engine, expire_on_commit=False, autoflush=False)
        for target, attr, value in [(ingest, 'get_redis', lambda: self.redis),
                                   (ingest, 'SessionLocal', self.factory),
                                   (ingest.settings, 'event_spool_path', str(Path(self.tmp.name) / 'events.jsonl'))]:
            p = patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.now = datetime.now(timezone.utc)
        self.payload = dict(device_id='offline', ts=int(self.now.timestamp()) - 10,
                            session_id='aaaaaaaaaaaa', posture_class=2, bad_duration_s=15,
                            pitch=1000, roll=0, motion_var=0, battery=90, trigger=2, fw_ver='0.4.2')

    def enqueue(self, payload=None):
        payload = dict(payload or self.payload)
        device_id = payload.pop('device_id')
        with self.factory() as db:
            with self.assertRaises(RuntimeError):
                ingest.ingest_event(db, device_id, PostureProperties(**payload))

    def pending(self):
        return [json.loads(line) for p in Path(self.tmp.name).glob('*.jsonl*')
                if p.suffix != '.rejected'
                for line in p.read_text(encoding='utf-8').splitlines() if line.strip()]

    def assert_restored(self, count):
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(PostureEvent)), count)
            day = ingest.utc8_date_str(self.payload["ts"])
            if ingest.utc8_date_str(self.payload["ts"] + 60) == day:
                r = stats.get_daily_report(db, 'offline', date.fromisoformat(day))
                self.assertEqual(r['event_count'], count)
                self.assertEqual(r['bad_s'], 15 * count)
        self.assertEqual(self.redis.session, {})
        self.assertEqual(self.redis.online_ts, -1)

    def test_spool_two_failed_replays_then_recovery_with_concurrent_append(self):
        self.enqueue()
        original = ingest._ingest_payload
        newer = {**self.payload, 'ts': self.payload['ts'] + 60}
        def append_during_replay(payload, raw):
            t = Thread(target=ingest._spool_append, args=(newer,))
            t.start()
            t.join(timeout=2)
            self.assertFalse(t.is_alive())
            return original(payload, raw)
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
        self.redis.queue.append(json.dumps(self.payload).encode("utf-8"))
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

    def test_non_duplicate_integrity_error_is_retained(self):
        self.redis.queue.append(json.dumps(self.payload).encode("utf-8"))
        class InvalidSession(Session):
            def flush(self, *args, **kwargs):
                raise IntegrityError('insert', {}, ValueError('not a duplicate'))
        with patch.object(ingest, 'SessionLocal', lambda: InvalidSession(bind=self.engine, autoflush=False)):
            self.assertEqual(ingest.drain_event_queue(), 0)
        self.assertEqual(len(self.redis.queue), 1)
        self.failing = False
        self.assertEqual(ingest.drain_event_queue(), 1)
        self.assert_restored(1)

    def test_queue_interruption_after_insert_before_ack(self):
        self.redis.queue.append(json.dumps(self.payload).encode("utf-8"))
        self.failing = False
        with patch.object(self.redis, "ack_queue_head", side_effect=SystemExit(91)):
            with self.assertRaises(SystemExit):
                ingest.drain_event_queue()
        self.assertEqual(len(self.redis.queue), 1)
        self.assert_restored(1)
        self.assertEqual(ingest.drain_event_queue(), 1)
        self.assertEqual(self.redis.queue, [])
        self.assert_restored(1)

    def test_unavailable_queue_leaves_head_for_next_replay(self):
        self.redis.queue.append(json.dumps(self.payload).encode("utf-8"))
        self.redis.available = False
        self.assertEqual(ingest.drain_event_queue(), 0)
        self.assertEqual(len(self.redis.queue), 1)
        self.assertEqual(self.pending(), [])
        self.failing = False
        self.redis.available = True
        self.assertEqual(ingest.drain_event_queue(), 1)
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

    def test_queue_and_spool_poison_are_quarantined(self):
        self.failing = False
        second = {**self.payload, "ts": self.payload["ts"] + 2}
        self.redis.queue.extend((b"bad JSON", b"\x81", json.dumps(self.payload).encode("utf-8")))
        path = Path(ingest.settings.event_spool_path)
        path.write_bytes(b"\x80\n[]\n{}\n" + json.dumps(second).encode("utf-8"))
        self.assertEqual(ingest.replay_pending_events(), 2)
        self.assertEqual(ingest.replay_pending_events(), 0)
        rejected = [json.loads(line) for line in path.with_suffix(".jsonl.rejected").read_text().splitlines() if line]
        self.assertEqual([base64.b64decode(record["raw_base64"]) for record in rejected],
                         [b"bad JSON", b"\x81", b"\x80", b"[]", b"{}"])
        self.assert_restored(2)

    def test_spool_write_failure_is_distinct_from_deferred_write(self):
        with patch.object(ingest.os, "fsync", side_effect=OSError("disk full")), self.factory() as db:
            with self.assertLogs(ingest.logger, level="CRITICAL") as logs:
                with self.assertRaises(ingest.IngestPersistenceError):
                    ingest.ingest_event(db, "offline", PostureProperties(**self.payload))
        self.assertIn("均失败", logs.output[0])

    def test_spool_capacity_counts_detached_snapshot_and_allows_replay(self):
        self.enqueue()
        with self.assertLogs(ingest.logger, level="ERROR"):
            self.assertEqual(ingest.drain_spool(), 0)
        pending = Path(ingest.settings.event_spool_path + ".pending")
        with patch.object(ingest.settings, "queue_spool_max_bytes", pending.stat().st_size):
            with self.assertRaisesRegex(OSError, "容量上限"):
                ingest._spool_append({**self.payload, "ts": self.payload["ts"] + 1})
            self.failing = False
            self.assertEqual(ingest.drain_spool(), 1)
            self.assertFalse(pending.exists())
        self.assert_restored(1)

    def test_spool_preserves_disk_reserve(self):
        with patch.object(ingest.shutil, "disk_usage", return_value=SimpleNamespace(free=1)):
            with self.assertRaisesRegex(OSError, "磁盘可用空间"):
                ingest._spool_append(self.payload)
        self.assertEqual(self.pending(), [])

    def test_quarantine_capacity_counts_live_spool_and_preserves_it(self):
        path = Path(ingest.settings.event_spool_path)
        original = b"x" * 512
        path.write_bytes(original)
        with patch.object(ingest.settings, "queue_spool_max_bytes", len(original)):
            with self.assertLogs(ingest.logger, level="ERROR"):
                preserved = ingest._quarantine(b"bad JSON", "queue:events", ValueError("bad"))
        self.assertFalse(preserved)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(path.with_name(path.name + ".rejected").exists())

    def test_spool_capacity_counts_rejected_and_rewrite_tmp(self):
        path = Path(ingest.settings.event_spool_path)
        rejected = path.with_name(path.name + ".rejected")
        tmp = path.with_name(path.name + ".pending.tmp")
        originals = {path: b"live\n", rejected: b"r" * 256, tmp: b"t" * 256}
        for item, content in originals.items():
            item.write_bytes(content)
        with patch.object(ingest.settings, "queue_spool_max_bytes", sum(map(len, originals.values()))):
            with self.assertRaisesRegex(OSError, "容量上限"):
                ingest._spool_append({**self.payload, "ts": self.payload["ts"] + 1})
        for item, content in originals.items():
            self.assertEqual(item.read_bytes(), content)

    def test_rewrite_capacity_failure_preserves_original(self):
        path = Path(ingest.settings.event_spool_path + ".pending")
        original = b"original\n"
        path.write_bytes(original)
        with patch.object(ingest.settings, "queue_spool_max_bytes", len(original)):
            with self.assertRaisesRegex(OSError, "容量上限"):
                ingest._spool_rewrite(path, [b"x" * 128])
        self.assertEqual(path.read_bytes(), original)

    def test_rewrite_disk_reserve_failure_preserves_original(self):
        path = Path(ingest.settings.event_spool_path + ".pending")
        original = b"old-event\n"
        path.write_bytes(original)
        with patch.object(ingest.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(OSError, "磁盘可用空间"):
                ingest._spool_rewrite(path, [b"new-event"])
        self.assertEqual(path.read_bytes(), original)

    def test_rollback_failure_still_spools_the_event(self):
        with self.factory() as db:
            with patch.object(db, "rollback", side_effect=OSError("connection lost")):
                with self.assertLogs(ingest.logger, level="WARNING"):
                    with self.assertRaises(ingest.IngestDeferred):
                        ingest.ingest_event(db, "offline", PostureProperties(**self.payload))
        self.assertEqual(len(self.pending()), 1)
        self.failing = False
        self.assertEqual(ingest.drain_spool(), 1)
        self.assert_restored(1)

    def test_late_future_backfill_and_replay_do_not_change_current_state(self):
        self.failing = False
        def write(*, replay=False, clock_valid=True, **overrides):
            with self.factory() as db:
                return ingest.ingest_event(db, "offline", PostureProperties(**{**self.payload, **overrides}),
                                           replay=replay, clock_valid=clock_valid)
        now = self.payload["ts"]
        write(ts=now + 3600, fw_ver="9.0.0")
        write(ts=now, fw_ver="0.4.2", bad_duration_s=120)
        write(ts=now - 1, fw_ver="0.2.0", session_id="bbbbbbbbbbbb")
        write(ts=now + 1, fw_ver="0.2.0", trigger=4, session_id="bbbbbbbbbbbb")
        write(ts=now + 2, fw_ver="0.2.0", replay=True, session_id="bbbbbbbbbbbb")
        write(ts=now + 3, fw_ver="0.2.0", clock_valid=False, session_id="bbbbbbbbbbbb")
        self.assertTrue(write(ts=now, fw_ver="0.2.0").deduped)
        self.assertEqual(self.redis.online_ts, now)
        self.assertEqual(self.redis.session["session_id"], self.payload["session_id"])
        self.assertEqual(self.redis.session["bad_s"], 60)
        with self.factory() as db:
            device = db.get(Device, "offline")
            self.assertEqual(device.fw_ver, "0.4.2")
            self.assertEqual(device.last_seen_at, datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
            self.assertEqual(db.scalar(select(func.count()).select_from(PostureEvent)), 5)

    def test_unsynced_reports_are_archived_without_joining_the_recovered_session(self):
        self.failing = False
        invalid = {**self.payload, "ts": 1, "ts_valid": 0}
        old_record = json.dumps(invalid).encode()
        self.redis.queue = [old_record, old_record]
        legacy_spool = {**invalid, "ts": 2}
        ingest._spool_append(legacy_spool)
        live_raw = {"properties": invalid, "extra": "raw observation"}
        with self.factory() as db:
            props = PostureProperties(**invalid)
            for deduped in (False, True):
                result = ingest.ingest_event(db, "offline", props, clock_valid=False, raw_report=live_raw)
                self.assertEqual(result.deduped, deduped)
            ingest.ingest_event(db, "offline", PostureProperties(**self.payload))
        self.assertEqual(ingest.replay_pending_events(), 0)
        self.assertEqual(self.redis.queue, [])
        with Session(self.engine) as db:
            self.assertEqual(db.scalars(select(PostureEvent.ts)).all(), [self.payload["ts"]])
            day = date.fromisoformat(ingest.utc8_date_str(self.payload["ts"]))
            self.assertEqual(stats.get_daily_report(db, "offline", day)["event_count"], 1)
        archive = Path(ingest.settings.event_spool_path + ".unsynced")
        raw = [json.loads(base64.b64decode(json.loads(line)["raw_base64"]))
               for line in archive.read_text(encoding="utf-8").splitlines() if line]
        self.assertCountEqual(raw, [live_raw, invalid, legacy_spool])

    def test_new_manual_spool_preserves_explicit_trust_even_at_sentinel(self):
        self.enqueue({**self.payload, "ts": 1})
        self.failing = False
        self.assertEqual(ingest.drain_spool(), 1)
        with Session(self.engine) as db:
            self.assertEqual(db.scalars(select(PostureEvent.ts)).all(), [1])

    def test_baseline_does_not_touch_session_and_reused_id_starts_after_close(self):
        self.failing = False
        def write(**overrides):
            with self.factory() as db:
                ingest.ingest_event(db, "offline", PostureProperties(**{**self.payload, **overrides}))
        now = self.payload["ts"]
        write()
        write(ts=now + 1, trigger=3, session_id="bbbbbbbbbbbb", posture_class=3)
        self.assertEqual(self.redis.session["session_id"], self.payload["session_id"])
        self.assertEqual(self.redis.session["bad_s"], 15)
        self.assertEqual(self.redis.online_ts, now + 1)
        write(ts=now + 2, posture_class=3)
        self.assertEqual(self.redis.session, {})
        write(ts=now + 3, bad_duration_s=6)
        self.assertEqual(self.redis.session["bad_s"], 6)
        self.assertEqual(self.redis.session["started_at"], datetime.fromtimestamp(now + 3, ingest.CST).isoformat())

    def test_reversed_cache_updates_keep_latest_snapshot(self):
        self.failing = False
        first_committed = Event()
        release_first = Event()
        errors = []
        update_state = self.redis.update_device_state
        base_ts = self.payload["ts"]

        def delayed_state(device_id, ts, *args):
            if ts == base_ts:
                first_committed.set()
                if not release_first.wait(2):
                    raise RuntimeError("timed out waiting for the second commit")
            return update_state(device_id, ts, *args)

        def write(**overrides):
            try:
                with self.factory() as db:
                    props = PostureProperties(**{**self.payload, **overrides})
                    ingest.ingest_event(db, "offline", props)
            except Exception as exc:
                errors.append(exc)

        with patch.object(self.redis, "update_device_state", side_effect=delayed_state):
            first = Thread(target=write)
            first.start()
            try:
                self.assertTrue(first_committed.wait(2))
                write(ts=base_ts + 1, bad_duration_s=7)
            finally:
                release_first.set()
                first.join(3)
        self.assertFalse(first.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(self.redis.session_ts, base_ts + 1)
        self.assertEqual(self.redis.session["bad_s"], 22)

    def test_process_exit_before_and_after_commit_retries_exactly_once(self):
        self.failing = False
        for offset, stage in enumerate(("after-flush", "before-commit", "after-commit")):
            with self.subTest(stage=stage):
                payload = {**self.payload, "ts": self.payload["ts"] + offset}
                child = subprocess.run(
                    [sys.executable, __file__, "--crash-stage", stage, str(self.db_path), json.dumps(payload)],
                    timeout=15, capture_output=True, text=True,
                )
                self.assertEqual(child.returncode, 91, child.stderr)
                with self.factory() as db:
                    result = ingest.ingest_event(db, "offline", PostureProperties(**payload))
                    self.assertEqual(result.deduped, stage == "after-commit")
        with self.factory() as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(PostureEvent)), 3)


def _terminate_during_ingest(stage, db_path, payload):
    engine = create_engine(URL.create("sqlite", database=db_path))

    class CrashSession(Session):
        def flush(self, *args, **kwargs):
            super().flush(*args, **kwargs)
            if stage == "after-flush":
                os._exit(91)

        def commit(self):
            if stage == "before-commit":
                os._exit(91)
            super().commit()
            os._exit(91)

    with CrashSession(bind=engine, autoflush=False) as db:
        ingest.ingest_event(db, payload["device_id"], PostureProperties(**payload))


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == "--crash-stage":
        _terminate_during_ingest(sys.argv[2], sys.argv[3], json.loads(sys.argv[4]))
    unittest.main()
