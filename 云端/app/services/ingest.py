import base64
import hashlib
import json
import logging
import os
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock

from sqlalchemy import case, func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cache import get_redis
from app.config import settings
from app.db import SessionLocal
from app.models import Device, PostureEvent
from app.schemas import PostureProperties, QueuedPostureEvent

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))
# ponytail: locks cover the current single-process API; use a shared lock before multi-worker deployment.
_spool_lock = RLock()
_replay_lock = RLock()
_QUEUE_KEY = "queue:events"
_INVALID_PAYLOAD = (ValueError, RecursionError)
_LEGACY_MIN_TRUSTED_TS = 946684800  # 2000-01-01 UTC


class IngestResult:
    def __init__(self, event_id=None, deduped=False):
        self.event_id = event_id
        self.deduped = deduped


class IngestDeferred(RuntimeError):
    """The database write failed and the event is in the durable local spool."""


class IngestPersistenceError(RuntimeError):
    """Neither database commit nor spool persistence could be confirmed."""


@dataclass
class CurrentSession:
    mode: str
    session_id: str = ""
    bad_s: int = 0
    started_at: str = ""


def utc8_date_str(ts: int) -> str:
    return datetime.fromtimestamp(ts, CST).strftime("%Y-%m-%d")


def _ingest_payload(payload: QueuedPostureEvent, raw: bytes) -> bool:
    # Older queue writers did not record the source; ts_valid=0 is also the
    # default for manual entries. Isolate implausible dates for reconciliation.
    if payload.clock_valid is False or (
        payload.clock_valid is None and payload.ts < _LEGACY_MIN_TRUSTED_TS and payload.ts_valid == 0
    ):
        _archive_untrusted_clock(payload.device_id, payload, raw)
        return False
    with SessionLocal() as db:
        ingest_event(db, payload.device_id, payload, product_id=payload.product_id, replay=True)
    return True


def _drain_event_queue() -> int:
    """旧队列的头部留到数据库提交或永久错误判定后再原子确认。"""
    r = get_redis()
    replayed = 0
    while True:
        raw = r.queue_head(_QUEUE_KEY)
        if raw is None:
            return replayed
        try:
            payload = QueuedPostureEvent.model_validate(json.loads(raw.decode("utf-8")))
        except _INVALID_PAYLOAD as exc:
            if not _quarantine(raw, _QUEUE_KEY, exc):
                return replayed
        else:
            try:
                replayed += _ingest_payload(payload, raw)
            except Exception:
                logger.exception("旧 Redis 队列重放失败，保留队首留待下次")
                return replayed
        if not r.ack_queue_head(_QUEUE_KEY, raw):
            return replayed


def _spool_path() -> Path:
    return Path(settings.event_spool_path)


def _spool_append(payload: dict) -> None:
    _spool_append_raw(json.dumps(payload, ensure_ascii=False))


def _spool_append_raw(raw: str) -> None:
    # Append and snapshot rotation share a short lock; DB replay never blocks producers.
    _append_record(_spool_path(), raw)


def _append_record(path: Path, raw: str) -> None:
    # A torn final line must never join the next full record.
    record = ("\n" + raw + "\n").encode("utf-8")
    with _spool_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        _check_spool_write(len(record))
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "ab") as f:
            f.write(record)
            f.flush()
            os.fsync(f.fileno())
        _sync_parent(path)


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _spool_files() -> tuple[Path, ...]:
    path = _spool_path()
    pending = path.with_name(path.name + ".pending")
    return (
        path,
        pending,
        path.with_name(path.name + ".rejected"),
        path.with_name(path.name + ".unsynced"),
        pending.with_name(pending.name + ".tmp"),
    )


def _archive_untrusted_clock(device_id: str, props: PostureProperties, raw: bytes) -> IngestResult:
    path = _spool_path()
    archive = path.with_name(path.name + ".unsynced")
    # Full observed payloads distinguish reports sharing the firmware sentinel.
    digest = hashlib.sha256(raw).hexdigest()
    entry = json.dumps({
        "sha256": digest,
        "device_id": device_id,
        "ts": props.ts,
        "raw_base64": base64.b64encode(raw).decode("ascii"),
    })
    encoded = entry.encode("utf-8")
    with _spool_lock:
        try:
            with archive.open("r+b") as f:
                for line in f:
                    if line.endswith(b"\n") and line.rstrip(b"\r\n") == encoded:
                        os.fsync(f.fileno())
                        _sync_parent(archive)
                        return IngestResult(deduped=True)
        except FileNotFoundError:
            pass
        _append_record(archive, entry)
    return IngestResult()


def _check_spool_write(additional: int, *, replaced: tuple[Path, ...] = ()) -> None:
    replaced_paths = set(replaced)
    size = sum(_file_size(path) for path in _spool_files() if path not in replaced_paths)
    if size + additional > settings.queue_spool_max_bytes:
        raise OSError("事件兜底或隔离文件已达容量上限")
    if shutil.disk_usage(_spool_path().parent).free - additional < settings.queue_spool_min_free_bytes:
        raise OSError("事件兜底路径磁盘可用空间低于保留量")


def _quarantine(raw: bytes, source: str, exc: Exception) -> bool:
    path = _spool_path()
    rejected = path.with_name(path.name + ".rejected")
    try:
        _append_record(rejected, json.dumps({
            "source": source,
            "reason": type(exc).__name__,
            "raw_base64": base64.b64encode(raw).decode("ascii"),
        }))
    except OSError:
        logger.exception("无法保存无效事件的隔离副本，保留在 %s", source)
        return False
    logger.error("已隔离 %s 中无效事件（%s）", source, type(exc).__name__)
    return True


def _sync_parent(path: Path) -> None:
    # The deployed Linux service also syncs directory entries for power-loss durability.
    if os.name != "nt":
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _spool_rewrite(path: Path, lines: list[bytes]) -> None:
    # Only rewrite the detached snapshot, never the live append file.
    with _spool_lock:
        if not lines:
            path.unlink(missing_ok=True)
            _sync_parent(path)
            return
        content = b"\n".join(lines) + b"\n"
        tmp = path.with_name(path.name + ".tmp")
        path.parent.mkdir(parents=True, exist_ok=True)
        _check_spool_write(len(content), replaced=(path, tmp))
        with tmp.open("wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
        _sync_parent(path)


def drain_event_queue() -> int:
    with _replay_lock:
        return _drain_event_queue()


def drain_spool() -> int:
    with _replay_lock:
        return _drain_spool()


def _drain_spool() -> int:
    path = _spool_path()
    pending = path.with_name(path.name + ".pending")
    with _spool_lock:
        if not pending.exists():
            if not path.exists():
                return 0
            path.replace(pending)
            _sync_parent(pending)
    try:
        lines = pending.read_bytes().split(b"\n")
    except Exception:
        logger.exception("本地兜底快照读取失败: %s", pending)
        return 0
    replayed = 0
    for idx, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            payload = QueuedPostureEvent.model_validate(json.loads(line.decode("utf-8")))
        except _INVALID_PAYLOAD as exc:
            if not _quarantine(line, f"spool:{idx + 1}", exc):
                return replayed
            continue
        try:
            replayed += _ingest_payload(payload, line)
        except Exception:
            logger.exception("本地兜底重放失败于第 %d 行，当前及剩余行留待下次", idx + 1)
            _spool_rewrite(pending, lines[idx:])
            return replayed
    _spool_rewrite(pending, [])
    return replayed


def replay_pending_events() -> int:
    """启动与运行期共用：Redis 队列 + 本地文件双通道重放。"""
    with _replay_lock:
        return _drain_event_queue() + _drain_spool()


def ingest_event(
    db: Session, device_id: str, props: PostureProperties, product_id=None, *,
    replay=False, clock_valid=True, raw_report=None,
) -> IngestResult:
    if not clock_valid:
        archive_payload = raw_report if raw_report is not None else {
            **props.model_dump(), "device_id": device_id, "product_id": product_id,
        }
        raw = json.dumps(archive_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        try:
            return _archive_untrusted_clock(device_id, props, raw)
        except OSError as exc:
            logger.exception("未校时事件持久化失败: device_id=%s ts=%d", device_id, props.ts)
            raise IngestPersistenceError("未校时事件持久化失败") from exc
    try:
        # Upsert before reading or adding events to serialize writes for this device.
        _ensure_device(db, device_id)
        device = db.get(Device, device_id, populate_existing=True)
        event_time = datetime.fromtimestamp(props.ts, timezone.utc).replace(tzinfo=None)
        current = (
            not replay and props.trigger != 4
            and (device.last_seen_at is None or event_time > device.last_seen_at)
            and _online_remaining(props.ts) > 0
        )
        evt = PostureEvent(
            device_id=device_id,
            session_id=props.session_id,
            ts=props.ts,
            posture_class=props.posture_class,
            bad_duration_s=props.bad_duration_s,
            pitch=props.pitch,
            roll=props.roll,
            motion_var=props.motion_var,
            battery=props.battery,
            fw_ver=props.fw_ver or None,
            trigger=props.trigger,
        )
        db.add(evt)
        db.flush()
        session = _current_session(db, device_id, props) if current else None
        if current:
            if product_id:
                device.product_id = product_id
            if props.fw_ver:
                device.fw_ver = props.fw_ver
            device.last_seen_at = event_time
        event_id = evt.id
        db.commit()
    except Exception as exc:
        rolled_back = _rollback_db(db)
        if rolled_back and isinstance(exc, IntegrityError) and _event_exists(db, device_id, props.ts):
            return IngestResult(None, deduped=True)
        if replay:
            raise
        try:
            _spool_append({
                **props.model_dump(), "device_id": device_id, "product_id": product_id,
                "clock_valid": clock_valid,
            })
        except OSError as spool_exc:
            logger.critical("事件落库与本地兜底写入均失败: device_id=%s ts=%d", device_id, props.ts,
                            exc_info=True)
            raise IngestPersistenceError("事件持久化失败") from spool_exc
        else:
            logger.warning("事件落库失败，已同步写入本地兜底: device_id=%s ts=%d",
                           device_id, props.ts, exc_info=True)
            raise IngestDeferred("事件已写入本地兜底") from exc

    if session is not None:
        _update_device_state(device_id, props.ts, session)
    return IngestResult(event_id)


def _ensure_device(db: Session, device_id: str) -> None:
    if db.get_bind().dialect.name == "sqlite":
        stmt = sqlite_insert(Device).values(device_id=device_id).on_conflict_do_nothing(
            index_elements=[Device.device_id],
        )
    else:
        stmt = mysql_insert(Device).values(device_id=device_id).on_duplicate_key_update(
            device_id=Device.device_id,
        )
    db.execute(stmt)


def _event_exists(db: Session, device_id: str, ts: int) -> bool:
    try:
        return db.scalar(select(PostureEvent.id).where(
            PostureEvent.device_id == device_id, PostureEvent.ts == ts,
        )) is not None
    except Exception:
        return False
    finally:
        _rollback_db(db)


def _rollback_db(db: Session) -> bool:
    try:
        db.rollback()
    except Exception:
        logger.exception("事件事务回滚失败，尝试断开数据库连接")
        try:
            db.invalidate()
        except Exception:
            logger.exception("无法重置事件数据库连接")
        return False
    return True


def _online_remaining(ts: int) -> int:
    age = int(datetime.now(timezone.utc).timestamp()) - ts
    return max(0, settings.online_ttl_s - age) if age >= 0 else 0


def _current_session(db: Session, device_id: str, props: PostureProperties) -> CurrentSession:
    if props.trigger == 3:
        return CurrentSession("baseline")
    if props.posture_class == 3:
        return CurrentSession("closed")

    # Send a snapshot, so reversed cache writes cannot omit an earlier committed delta.
    bad = case(
        (PostureEvent.posture_class.in_((1, 2)), case(
            (PostureEvent.bad_duration_s > 60, 60), else_=PostureEvent.bad_duration_s,
        )),
        else_=0,
    )
    last_end = db.scalar(select(func.max(PostureEvent.ts)).where(
        PostureEvent.device_id == device_id,
        PostureEvent.session_id == props.session_id,
        PostureEvent.ts < props.ts,
        PostureEvent.trigger != 3,
        PostureEvent.posture_class == 3,
    ))
    bad_s, started_ts = db.execute(select(func.sum(bad), func.min(PostureEvent.ts)).where(
        PostureEvent.device_id == device_id,
        PostureEvent.session_id == props.session_id,
        PostureEvent.ts > (last_end if last_end is not None else -1),
        PostureEvent.ts <= props.ts,
        PostureEvent.trigger.in_((1, 2)),
        PostureEvent.posture_class.in_((0, 1, 2)),
    )).one()
    started_at = datetime.fromtimestamp(started_ts, CST).isoformat()
    return CurrentSession("active", props.session_id, bad_s, started_at)


def _update_device_state(device_id: str, ts: int, session: CurrentSession) -> None:
    try:
        online_ttl = _online_remaining(ts)
        if online_ttl:
            get_redis().update_device_state(
                device_id, ts, online_ttl, settings.session_ttl_s,
                session.mode, session.session_id, session.bad_s, session.started_at,
            )
    except Exception:
        logger.debug("Redis 侧状态更新失败（已降级为 no-op）")
