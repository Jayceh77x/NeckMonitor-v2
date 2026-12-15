import logging
import math
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cache import get_redis
from app.config import settings
from app.models import DailyStat, PostureEvent

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))
BAD_CLASSES = (1, 2)



def day_bounds(d: date):
    start_ts = int(datetime.combine(d, time.min, tzinfo=CST).timestamp())
    return start_ts, start_ts + 86400


def today_cst() -> date:
    return datetime.now(CST).date()


def risk_level_of(bad_ratio: float) -> int:
    if bad_ratio >= 0.5:
        return 3
    if bad_ratio >= 0.3:
        return 2
    if bad_ratio >= 0.15:
        return 1
    return 0


def _empty_hourly():
    return [{"hour": h, "total_s": 0, "bad_s": 0, "bad_ratio": 0.0, "count": 0} for h in range(24)]


def _worst_hour(hourly: list):
    worst = max(hourly, key=lambda b: b["bad_s"])
    return worst["hour"] if worst["bad_s"] > 0 else None


def get_daily_report(db: Session, device_id: str, d: date, *, persist: bool = True) -> dict:
    cache_key = f"cache:report:daily:{device_id}:{d.isoformat()}"
    if persist:
        r = get_redis()
        cached = r.get_json(cache_key)
        if isinstance(cached, dict) and "bad_total_s" in cached:
            return cached

    start_ts, end_ts = day_bounds(d)
    events = db.execute(
        select(
            PostureEvent.session_id,
            PostureEvent.posture_class,
            PostureEvent.bad_duration_s,
            PostureEvent.pitch,
            PostureEvent.roll,
            PostureEvent.ts,
            PostureEvent.trigger,
        )
        .where(
            PostureEvent.device_id == device_id,
        )
    ).all()

    hourly = _empty_hourly()
    bad_s = 0
    cnt = 0
    pitch_sum = 0
    roll_sum = 0
    sessions = {}
    # Read complete sessions so a midnight boundary does not reset their start.
    # ponytail: per-device history scan; narrow by indexed session bounds if history grows.
    for event in events:
        session_id, cls, bad_dur, pitch, roll, ts, trigger = event
        if trigger == 3:
            continue
        if session_id:
            sessions.setdefault(session_id, []).append(event)
        if cls is None or cls == 3 or not start_ts <= ts < end_ts:
            continue
        bucket = hourly[(ts - start_ts) // 3600]
        cnt += 1
        pitch_sum += pitch or 0
        roll_sum += roll or 0
        bucket["count"] += 1
        # Each report carries a new increment. Its Beijing timestamp owns the
        # entire increment, independently of estimated monitoring coverage.
        if cls in BAD_CLASSES:
            duration = max(0, min(bad_dur or 0, 60))
            bad_s += duration
            bucket["bad_s"] += duration

    # Session ids can recur in imported history. Do not infer continuous wear
    # across a silence longer than the existing session TTL.
    segments = []
    for rows in sessions.values():
        rows.sort(key=lambda row: row.ts)
        segment = []
        for row in rows:
            if segment and (segment[-1].posture_class == 3 or row.ts - segment[-1].ts > settings.session_ttl_s):
                segments.append(segment)
                segment = []
            segment.append(row)
        segments.append(segment)

    worn_sessions = set()
    for rows in segments:
        worn = [row for row in rows if row.posture_class is not None and row.posture_class != 3]
        if not worn:
            continue
        lo = worn[0].ts
        # Last report (including removal) ends the measured span. Only the
        # contract's minimum extends a short session beyond that timestamp.
        stop = max(lo + 60, rows[-1].ts)
        cur, end = max(lo, start_ts), min(stop, end_ts)
        if cur >= end:
            continue
        worn_sessions.add(rows[0].session_id)
        while cur < end:
            hour = (cur - start_ts) // 3600
            seg_end = min(end, start_ts + (hour + 1) * 3600)
            hourly[hour]["total_s"] += seg_end - cur
            cur = seg_end
    for bucket in hourly:
        if bucket["total_s"]:
            bucket["bad_ratio"] = round(bucket["bad_s"] / bucket["total_s"], 4)

    total_s = sum(b["total_s"] for b in hourly)
    bad_ratio = round(bad_s / total_s, 4) if total_s else 0.0
    report = {
        "device_id": device_id,
        "date": d.isoformat(),
        "total_s": total_s,
        "bad_s": bad_s,
        "bad_ratio": bad_ratio,
        "avg_pitch": round(pitch_sum / cnt, 1) if cnt else 0.0,
        "avg_roll": round(roll_sum / cnt, 1) if cnt else 0.0,
        "hourly": hourly,
        "event_count": cnt,
        "bad_total_s": bad_s,
        "session_cnt": len(worn_sessions),
        "worst_hour": _worst_hour(hourly),
        "risk_level": risk_level_of(bad_ratio),
    }

    if persist:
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


def get_personal_baseline(db: Session, device_id: str, today: date) -> tuple[float, float] | None:
    """返回历史每日平均俯仰角的 P80，以及有佩戴记录日的不良时长均值。"""
    pitches = []
    bad_durations = []
    for days_ago in range(1, settings.baseline_window_days + 1):
        report = get_daily_report(db, device_id, today - timedelta(days=days_ago))
        if report["total_s"] > 0:
            pitches.append(report["avg_pitch"])
            bad_durations.append(report["bad_total_s"])

    if len(pitches) < 3:
        return None

    # ponytail: 稀疏上报只反映已记录事件的姿态分布，使用按日等权的经验分位数。
    pitch_p80 = sorted(pitches)[math.ceil(len(pitches) * 0.8) - 1]
    return max(0.0, pitch_p80), sum(bad_durations) / len(bad_durations)


def get_trend(db: Session, device_id: str, days: int, *, persist: bool = True) -> dict:
    points = []
    series = []
    values = []
    today = today_cst()
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        report = get_daily_report(db, device_id, d, persist=persist)
        points.append({
            "date": report["date"],
            "total_s": report["total_s"],
            "bad_s": report["bad_s"],
            "bad_ratio": report["bad_ratio"],
        })
        series.append({
            "date": report["date"],
            "bad_total_s": report["bad_total_s"],
            "risk_level": report["risk_level"],
        })
        values.append(report["bad_total_s"])

    mean = sum(values) / len(values) if values else 0.0
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values)) if values else 0.0
    return {
        "points": points,
        "series": series,
        "baseline": {
            "bad_total_s_mean": round(mean, 1),
            "bad_total_s_std": round(std, 1),
        },
        "trend": _trend_label(values),
    }


def _trend_label(values: list) -> str:
    if not values:
        return "stable"
    window_mean = sum(values) / len(values)
    if window_mean <= 0:
        return "stable"
    recent = values[-3:]
    recent_mean = sum(recent) / len(recent)
    delta = (recent_mean - window_mean) / window_mean
    if delta < -0.1:
        return "improving"
    if delta > 0.1:
        return "worsening"
    return "stable"
