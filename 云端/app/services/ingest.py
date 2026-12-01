import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cache import get_redis
from app.config import settings
from app.db import SessionLocal
from app.models import Device, PostureEvent
from app.schemas import PostureProperties

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))


class IngestResult:
    def __init__(self, event_id=None, deduped=False):
        self.event_id = event_id
        self.deduped = deduped


def utc8_date_str(ts: int) -> str:
    return datetime.fromtimestamp(ts, CST).strftime("%Y-%m-%d")


def _ingest_payload(payload: dict) -> None:
    """重放一条兜底报文。重放前删 dedup key：当初入库失败时 key 已写，不清会被去重挡住。"""
    payload = dict(payload)
    device_id = payload.pop("device_id")
    product_id = payload.pop("product_id", None)
    props = PostureProperties.model_validate(payload)
    get_redis().delete(f"dedup:evt:{device_id}:{props.ts}")
    with SessionLocal() as db:
        ingest_event(db, device_id, props, product_id=product_id)


def drain_event_queue() -> int:
    """重放 Redis 兜底队列 queue:events（契约 §5）。失败条目由 ingest_event 重新入队，本次中止。"""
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
            logger.exception("queue:events 重放失败，剩余条目留待下次")
            return replayed


def _spool_path() -> Path:
    return Path(settings.event_spool_path)


def _spool_append(payload: dict) -> None:
    """Redis 也不可用时的最后兜底：append-only 本地 jsonl，绝不能让事件静默丢失。"""
    path = _spool_path()
    try:
        if path.parent != Path("."):
            path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        logger.error("DB 与 Redis 均不可用，事件已写入本地兜底文件: %s", path)
    except Exception:
        logger.exception("本地兜底文件写入失败，本条事件无法保存: device=%s", payload.get("device_id"))


def _spool_rewrite(lines: list) -> None:
    path = _spool_path()
    try:
        if not lines:
            path.unlink(missing_ok=True)
            return
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(path)
    except Exception:
        logger.exception("本地兜底文件重写失败: %s", path)


def drain_spool() -> int:
    """重放本地兜底文件。失败条目已被 ingest_event 重新入队/入文件，这里只保留未处理的剩余行。"""
    path = _spool_path()
    if not path.exists():
        return 0
    try:
        lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    except Exception:
        logger.exception("本地兜底文件读取失败: %s", path)
        return 0
    replayed = 0
    for idx, line in enumerate(lines):
        try:
            _ingest_payload(json.loads(line))
            replayed += 1
        except Exception:
            logger.exception("本地兜底重放失败于第 %d 行，剩余 %d 行留待下次", idx + 1, len(lines) - idx - 1)
            _spool_rewrite(lines[idx + 1:])
            return replayed
    _spool_rewrite([])
    return replayed


def replay_pending_events() -> int:
    """启动与运行期共用：Redis 队列 + 本地文件双通道重放。"""
    return drain_event_queue() + drain_spool()


def ingest_event(db: Session, device_id: str, props: PostureProperties, product_id=None) -> IngestResult:
    r = get_redis()
    dedup_key = f"dedup:evt:{device_id}:{props.ts}"
    if r.set_nx(dedup_key, settings.dedup_ttl_s) is False:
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
    except IntegrityError:
        db.rollback()
        logger.info("事件已存在，DB 唯一约束去重: %s", dedup_key)
        return IngestResult(None, deduped=True)
    except Exception:
        db.rollback()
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
        r.delete(f"cache:report:daily:{device_id}:{utc8_date_str(props.ts)}")
    except Exception:
        logger.debug("Redis 侧状态更新失败（已降级为 no-op）")

    return IngestResult(evt.id, False)