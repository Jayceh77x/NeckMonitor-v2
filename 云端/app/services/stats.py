import logging
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cache import get_redis
from app.config import settings
from app.models import DailyStat, PostureEvent

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))
BAD_CLASSES = (1, 2, 3)


def day_bounds(d: date):
    start_ts = int(datetime.combine(d, time.min, tzinfo=CST).timestamp())
    return start_ts, start_ts + 86400


def today_cst() -> date:
    return datetime.now(CST).date()


def _empty_hourly():
    return [{"hour": h, "total_s": 0, "bad_s": 0, "bad_ratio": 0.0, "count": 0} for h in range(24)]


def get_daily_report(db: Session, device_id: str, d: date) -> dict:
    r = get_redis()
    cache_key = f"cache:report:daily:{device_id}:{d.isoformat()}"
    cached = r.get_json(cache_key)
    if cached is not None:
        return cached

    start_ts, end_ts = day_bounds(d)
    events = db.execute(
        select(PostureEvent.posture_class, PostureEvent.pitch, PostureEvent.roll, PostureEvent.ts)
        .where(
            PostureEvent.device_id == device_id,
            PostureEvent.ts >= start_ts,
            PostureEvent.ts < end_ts,
        )
    ).all()

    hourly = _empty_hourly()
    total_cnt = 0
    bad_cnt = 0
    pitch_sum = 0
    roll_sum = 0
    for cls, pitch, roll, ts in events:
        hour = datetime.fromtimestamp(ts, CST).hour
        bucket = hourly[hour]
        bucket["count"] += 1
        bucket["total_s"] += settings.sample_interval_s
        total_cnt += 1
        pitch_sum += pitch or 0
        roll_sum += roll or 0
        if cls in BAD_CLASSES:
            bad_cnt += 1
            bucket["bad_s"] += settings.sample_interval_s
    for bucket in hourly:
        if bucket["total_s"]:
            bucket["bad_ratio"] = round(bucket["bad_s"] / bucket["total_s"], 4)

    total_s = total_cnt * settings.sample_interval_s
    bad_s = bad_cnt * settings.sample_interval_s
    report = {
        "device_id": device_id,
        "date": d.isoformat(),
        "total_s": total_s,
        "bad_s": bad_s,
        "bad_ratio": round(bad_s / total_s, 4) if total_s else 0.0,
        "avg_pitch": round(pitch_sum / total_cnt, 1) if total_cnt else 0.0,
        "avg_roll": round(roll_sum / total_cnt, 1) if total_cnt else 0.0,
        "hourly": hourly,
        "event_count": total_cnt,
    }

    _upsert_daily_stat(db, device_id, d, report)
    r.set_json(cache_key, report, settings.report_cache_ttl_s)
    return report


def _upsert_daily_stat(db: Session, device_id: str, d: date, report: dict) -> None:
    try:
        stat = db.execute(
            select(DailyStat).where(DailyStat.device_id == device_id, DailyStat.stat_date == d)
        ).scalar_one_or_none()
        if stat is None:
            stat = DailyStat(device_id=device_id, stat_date=d)
            db.add(stat)
        stat.total_s = report["total_s"]
        stat.bad_s = report["bad_s"]
        stat.bad_ratio = report["bad_ratio"]
        stat.avg_pitch = report["avg_pitch"]
        stat.avg_roll = report["avg_roll"]
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("daily_stat 回填失败（不影响接口返回）")


def get_trend(db: Session, device_id: str, days: int) -> list:
    points = []
    today = today_cst()
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        report = get_daily_report(db, device_id, d)
        points.append({
            "date": report["date"],
            "total_s": report["total_s"],
            "bad_s": report["bad_s"],
            "bad_ratio": report["bad_ratio"],
        })
    return points