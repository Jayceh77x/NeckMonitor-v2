import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cache import get_redis
from app.config import settings
from app.db import SessionLocal
from app.models import Device, PostureEvent
from app.schemas import PostureProperties

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))
# ponytail: locks cover the current single-process API; use a shared lock before multi-worker deployment.
_spool_lock = RLock()
_replay_lock = RLock()


class IngestResult:
    def __init__(self, event_id=None, deduped=False):
        self.event_id = event_id
        self.deduped = deduped


def utc8_date_str(ts: int) -> str:
    return datetime.fromtimestamp(ts, CST).strftime("%Y-%m-%d")


def _ingest_payload(payload: dict) -> None:
    """重放绕过 Redis 去重，依靠 DB 唯一约束；失败由原待传存储保留。"""
    payload = dict(payload)
    device_id = payload.pop("device_id")
    product_id = payload.pop("product_id", None)
    props = PostureProperties.model_validate(payload)
    with SessionLocal() as db:
        ingest_event(db, device_id, props, product_id=product_id, replay=True)


def _drain_event_queue() -> int:
    """失败条目只由重放方恢复一次；Redis 恢复失败则保存在本地。"""
    r = get_redis()
    replayed = 0
    while True:
        raw = r.lpop("queue:events")
        if raw is None:
            return replayed
        try:
            _ingest_payload(json.loads(raw))
            replayed += 1
        except Exception:
            if not r.rpush("queue:events", raw):
                _spool_append_raw(raw)
            logger.exception("queue:events 重放失败，当前条目已保留，剩余条目留待下次")
            return replayed


def _spool_path() -> Path:
    return Path(settings.event_spool_path)


def _spool_append(payload: dict) -> None:
    _spool_append_raw(json.dumps(payload, ensure_ascii=False))


def _spool_append_raw(raw: str) -> None:
    # Append and snapshot rotation share a short lock; DB replay never blocks producers.
    with _spool_lock:
        path = _spool_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(raw + "\n")


def _spool_rewrite(path: Path, lines: list) -> None:
    # Only rewrite the detached snapshot, never the live append file.
    if not lines:
        path.unlink(missing_ok=True)
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)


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
    try:
        lines = [line for line in pending.read_text(encoding="utf-8").splitlines() if line.strip()]
    except Exception:
        logger.exception("本地兜底快照读取失败: %s", pending)
        return 0
    replayed = 0
    for idx, line in enumerate(lines):
        try:
            _ingest_payload(json.loads(line))
            replayed += 1
        except Exception:
            logger.exception("本地兜底重放失败于第 %d 行，当前及剩余行留待下次", idx + 1)
            _spool_rewrite(pending, lines[idx:])
            return replayed
    _spool_rewrite(pending, [])
    return replayed


def replay_pending_events() -> int:
    """启动与运行期共用：Redis 队列 + 本地文件双通道重放。"""
    with _replay_lock:
        return drain_event_queue() + drain_spool()


def ingest_event(db: Session, device_id: str, props: PostureProperties, product_id=None, *, replay=False) -> IngestResult:
    r = get_redis()
    dedup_key = f"dedup:evt:{device_id}:{props.ts}"
    if not replay and r.set_nx(dedup_key, settings.dedup_ttl_s) is False:
        return IngestResult(None, deduped=True)

    payload = {"device_id": device_id, "product_id": product_id, **props.model_dump()}

    try:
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

        device = db.get(Device, device_id)
        if device is None:
            device = Device(device_id=device_id, product_id=product_id)
            db.add(device)
        if product_id:
            device.product_id = product_id
        if props.fw_ver:
            device.fw_ver = props.fw_ver
        device.last_seen_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
    except Exception as exc:
        db.rollback()
        if isinstance(exc, IntegrityError):
            # Only a confirmed (device_id, ts) collision is a successful replay.
            try:
                existing = db.scalar(select(PostureEvent.id).where(
                    PostureEvent.device_id == device_id, PostureEvent.ts == props.ts))
            except Exception:
                db.rollback()
                existing = None
            if existing is not None:
                logger.info("事件已存在，DB 唯一约束去重: %s", dedup_key)
                return IngestResult(None, deduped=True)
        if replay:
            raise
        if r.rpush("queue:events", json.dumps(payload, ensure_ascii=False)):
            logger.exception("事件落库失败，已写入兜底队列 queue:events")
        else:
            logger.exception("事件落库失败且 Redis 队列不可用，转本地兜底文件")
            _spool_append(payload)
        raise

    try:
        r.set(f"dev:online:{device_id}", "1", settings.online_ttl_s)
        if props.session_id:
            sess_key = f"sess:cur:{device_id}"
            cur = r.hget_all(sess_key)
            if cur.get("session_id") != props.session_id:
                r.hset(sess_key, {
                    "session_id": props.session_id,
                    "bad_duration_s": 0,
                    "started_at": datetime.now(CST).isoformat(),
                })
            r.hincrby(sess_key, "bad_duration_s", props.bad_duration_s)
            r.expire(sess_key, settings.session_ttl_s)
        # A session/report window can change adjacent days as well as the timestamp day.
        r.delete_pattern(f"cache:report:daily:{device_id}:*")
    except Exception:
        logger.debug("Redis 侧状态更新失败（已降级为 no-op）")

    return IngestResult(evt.id, False)