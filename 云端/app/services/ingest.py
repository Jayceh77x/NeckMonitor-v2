import json
import logging
from datetime import datetime, timedelta, timezone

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


def drain_event_queue() -> int:
    """启动时重放兜底队列 queue:events（契约 §5）。

    重放前先删 dedup key：当初入库失败时 dedup key 已写入，若不清掉会被去重挡住，
    数据就永久丢了。失败条目由 ingest_event 重新入队，本次中止、下次启动再试。
    """
    r = get_redis()
    replayed = 0
    while True:
        raw = r.lpop("queue:events")
        if raw is None:
            return replayed
        try:
            payload = json.loads(raw)
            device_id = payload.pop("device_id")
            product_id = payload.pop("product_id", None)
            props = PostureProperties.model_validate(payload)
        except Exception:
            logger.exception("queue:events 存在无法解析的条目，已跳过: %s", raw[:200])
            continue
        r.delete(f"dedup:evt:{device_id}:{props.ts}")
        try:
            with SessionLocal() as db:
                ingest_event(db, device_id, props, product_id=product_id)
            replayed += 1
        except Exception:
            logger.exception("queue:events 重放失败，剩余条目留待下次启动")
            return replayed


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
    except Exception:
        db.rollback()
        logger.exception("事件落库失败，写入兜底队列 queue:events")
        r.rpush("queue:events", json.dumps(payload, ensure_ascii=False))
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