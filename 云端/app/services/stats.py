import math
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import case, func, literal, select, union, union_all
from sqlalchemy.orm import Session, aliased

from app.config import settings
from app.models import PostureEvent

CST = timezone(timedelta(hours=8))
BAD_CLASSES = (1, 2)
MIN_SESSION_S = 60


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


def report_is_comparable(report: dict) -> bool:
    return 0 <= report["bad_s"] <= report["total_s"] and report["total_s"] > 0


def is_observed_day(report: dict) -> bool:
    """A closed day can support a comparison if it has more than a single sample."""
    return report_is_comparable(report) and report["event_count"] >= 2


def _event_and_span_query(start: int, end: int, device_id: str | None):
    event = PostureEvent
    sample = select(
        event.device_id,
        event.ts.label("ts"),
        event.posture_class.label("cls"),
        event.trigger.label("trigger"),
        event.bad_duration_s.label("bad"),
        event.pitch,
        event.roll,
        event.session_id,
    ).where(event.ts >= start, event.ts < end)
    if device_id is not None:
        sample = sample.where(event.device_id == device_id)
    samples = sample.cte()

    # Only a short prefix, the requested window and one necessary successor can
    # affect a span. Device edges also discover a session crossing an empty day.
    lower = start - (MIN_SESSION_S - 1)

    def eligible(alias):
        return alias.trigger != 3, alias.session_id.is_not(None), alias.session_id != ""

    if device_id is None:
        devices = select(samples.c.device_id.label("device_id")).distinct().cte()
    else:
        devices = select(literal(device_id).label("device_id")).cte()
    device_join = event.device_id == devices.c.device_id

    nearby_candidates = select(event.device_id, event.session_id).join(devices, device_join).where(
        event.ts >= lower, event.ts < end, *eligible(event),
    )

    previous = aliased(event)
    previous_ts = select(func.max(previous.ts)).where(
        previous.device_id == devices.c.device_id, previous.ts < lower, *eligible(previous),
    ).scalar_subquery()
    previous_candidate = select(event.device_id, event.session_id).join(devices, device_join).where(
        event.ts == previous_ts, event.ts < lower, *eligible(event),
    )

    following = aliased(event)
    following_ts = select(func.min(following.ts)).where(
        following.device_id == devices.c.device_id, following.ts >= lower, *eligible(following),
    ).scalar_subquery()
    following_candidate = select(event.device_id, event.session_id).join(devices, device_join).where(
        event.ts == following_ts, event.ts >= lower, *eligible(event),
    )
    candidates = union(nearby_candidates, previous_candidate, following_candidate).cte()

    def on_candidate(alias):
        return (alias.device_id == candidates.c.device_id) & (alias.session_id == candidates.c.session_id)

    columns = event.device_id, event.session_id, event.id, event.ts, event.posture_class.label("cls")
    candidate_exists = select(literal(1)).select_from(candidates).where(on_candidate(event)).exists()
    nearby_filters = [event.ts >= lower, event.ts < end, event.trigger != 3, candidate_exists]
    if device_id is None:
        nearby_filters.append(event.device_id.in_(select(samples.c.device_id)))
    else:
        nearby_filters.append(event.device_id == device_id)
    nearby = select(*columns).where(*nearby_filters)

    def event_column(column, ts):
        return select(column).where(on_candidate(event), event.ts == ts).scalar_subquery()

    # A pre-lower class 3 supplies the segment break. Any other pre-lower row
    # has its 60 s floor ending by start, so older rows cannot affect the result.
    prefix_event = aliased(event)
    prefix_ts = select(func.max(prefix_event.ts)).where(
        prefix_event.device_id == candidates.c.device_id,
        prefix_event.session_id == candidates.c.session_id,
        prefix_event.ts < lower,
        prefix_event.trigger != 3,
    ).scalar_subquery()
    prefix = select(
        candidates.c.device_id, candidates.c.session_id,
        event_column(event.id, prefix_ts).label("id"), prefix_ts.label("ts"),
        event_column(event.posture_class, prefix_ts).label("cls"),
    ).where(prefix_ts.is_not(None))

    successor_event = aliased(event)
    successor_ts = select(func.min(successor_event.ts)).where(
        successor_event.device_id == candidates.c.device_id,
        successor_event.session_id == candidates.c.session_id,
        successor_event.ts >= end,
        successor_event.trigger != 3,
    ).scalar_subquery()
    successor = select(
        candidates.c.device_id, candidates.c.session_id,
        event_column(event.id, successor_ts).label("id"), successor_ts.label("ts"),
        event_column(event.posture_class, successor_ts).label("cls"),
    ).where(successor_ts.is_not(None))
    relevant = union_all(prefix, nearby, successor).cte()

    # Count previous removals within each session. The removal closes the
    # preceding segment and the next sample starts a new one, even if IDs recur.
    segment = func.count(case((relevant.c.cls == 3, 1))).over(
        partition_by=(relevant.c.device_id, relevant.c.session_id),
        order_by=(relevant.c.ts, relevant.c.id),
        rows=(None, -1),
    )
    labeled = select(
        relevant.c.device_id, relevant.c.session_id, relevant.c.ts, relevant.c.cls,
        segment.label("segment"),
    ).cte()
    first_worn = func.min(case((labeled.c.cls != 3, labeled.c.ts)))
    last = func.max(labeled.c.ts)
    spans = select(
        labeled.c.device_id, labeled.c.session_id,
        first_worn.label("first_ts"), last.label("last_ts"),
    ).group_by(labeled.c.device_id, labeled.c.session_id, labeled.c.segment).having(
        first_worn < end,
        (last > start) | (first_worn > start - MIN_SESSION_S),
    ).cte()

    # A single statement reads samples and session boundaries from one database snapshot.
    placeholder = literal(0)
    return union_all(
        select(
            literal(False), samples.c.device_id, samples.c.session_id, samples.c.ts,
            samples.c.cls, samples.c.trigger, samples.c.bad, samples.c.pitch, samples.c.roll,
        ),
        select(
            literal(True), spans.c.device_id, spans.c.session_id, spans.c.first_ts,
            spans.c.last_ts, placeholder, placeholder, placeholder, placeholder,
        ),
    )


def _empty_report(device_id: str, d: date) -> dict:
    return {
        "device_id": device_id,
        "date": d.isoformat(),
        "total_s": 0,
        "bad_s": 0,
        "bad_ratio": 0.0,
        "avg_pitch": 0.0,
        "avg_roll": 0.0,
        "hourly": [
            {"hour": h, "total_s": 0, "bad_s": 0, "bad_ratio": 0.0, "count": 0}
            for h in range(24)
        ],
        "event_count": 0,
        "bad_total_s": 0,
        "session_cnt": 0,
        "worst_hour": None,
        "risk_level": 0,
        "_sessions": set(),
    }


def _add_sample(report: dict, hour: int, cls: int, bad: int, pitch: int, roll: int) -> None:
    bucket = report["hourly"][hour]
    report["event_count"] += 1
    report["avg_pitch"] += pitch or 0
    report["avg_roll"] += roll or 0
    bucket["count"] += 1
    # Every increment remains assigned to the hour of its event.
    if cls in BAD_CLASSES:
        duration = max(0, min(bad or 0, 60))
        bucket["bad_s"] += duration
        report["bad_s"] += duration


def _finish_report(report: dict) -> dict:
    for bucket in report["hourly"]:
        if bucket["total_s"]:
            bucket["bad_ratio"] = round(bucket["bad_s"] / bucket["total_s"], 4)

    report["total_s"] = sum(bucket["total_s"] for bucket in report["hourly"])
    count = report["event_count"]
    report["avg_pitch"] = round(report["avg_pitch"] / count, 1) if count else 0.0
    report["avg_roll"] = round(report["avg_roll"] / count, 1) if count else 0.0
    report["session_cnt"] = len(report.pop("_sessions"))
    report["bad_total_s"] = report["bad_s"]
    if report["bad_s"]:
        report["worst_hour"] = max(report["hourly"], key=lambda b: b["bad_s"])["hour"]
    ratio = report["bad_s"] / report["total_s"] if report["total_s"] else 0.0
    report["bad_ratio"] = round(ratio, 4)
    report["risk_level"] = risk_level_of(ratio)
    return report


def _reports_in_window(
    db: Session, first: date, last: date, device_id: str | None,
) -> dict[tuple[str, date], dict]:
    start, _ = day_bounds(first)
    _, end = day_bounds(last)
    reports = {}

    def report_at(ts: int, ident: str) -> tuple[dict, int]:
        day_offset, seconds = divmod(ts - start, 86400)
        d = first + timedelta(days=day_offset)
        key = (ident, d)
        if key not in reports:
            reports[key] = _empty_report(ident, d)
        return reports[key], seconds // 3600

    # No cache or materialized write on the read path. An old request cannot
    # replace a newer report, even if Redis invalidation failed.
    statement = _event_and_span_query(start, end, device_id)

    for is_span, ident, sid, ts, cls_or_end, trigger, bad, pitch, roll in db.execute(statement):
        if is_span:
            stop = min(max(ts + MIN_SESSION_S, cls_or_end), end)
            cursor = max(start, ts)
            while cursor < stop:
                report, hour = report_at(cursor, ident)
                bucket_end = min(stop, cursor + 3600 - (cursor - start) % 3600)
                report["_sessions"].add(sid)
                report["hourly"][hour]["total_s"] += bucket_end - cursor
                cursor = bucket_end
        else:
            report, hour = report_at(ts, ident)
            if trigger != 3 and cls_or_end is not None and cls_or_end != 3:
                _add_sample(report, hour, cls_or_end, bad, pitch, roll)

    return {key: _finish_report(report) for key, report in reports.items()}


def get_daily_reports(db: Session, device_id: str, first: date, last: date) -> list[dict]:
    if first > last:
        return []
    reports = _reports_in_window(db, first, last, device_id)
    days = (first + timedelta(days=i) for i in range((last - first).days + 1))
    return [
        reports.get((device_id, day)) or _finish_report(_empty_report(device_id, day))
        for day in days
    ]


def get_daily_report(db: Session, device_id: str, d: date, *, persist: bool = True) -> dict:
    """Read the report. The persist keyword is retained for existing read-only callers."""
    return get_daily_reports(db, device_id, d, d)[0]


def get_group_reports(db: Session, d: date) -> list[dict]:
    return list(_reports_in_window(db, d, d, None).values())


def get_personal_baseline(db: Session, device_id: str, today: date) -> tuple[float, float] | None:
    """Return P80 of daily sample-average pitch and mean bad seconds for observed days."""
    days = get_daily_reports(
        db, device_id, today - timedelta(days=settings.baseline_window_days),
        today - timedelta(days=1),
    )
    observed = [report for report in days if is_observed_day(report)]
    if len(observed) < 3:
        return None
    pitches = sorted(report["avg_pitch"] for report in observed)
    pitch_p80 = pitches[math.ceil(len(pitches) * 0.8) - 1]
    return max(0.0, pitch_p80), sum(report["bad_s"] for report in observed) / len(observed)


def get_trend(db: Session, device_id: str, days: int, *, persist: bool = True) -> dict:
    today = today_cst()
    reports = get_daily_reports(db, device_id, today - timedelta(days=days - 1), today)
    closed = reports[:-1]
    values = [report["bad_s"] for report in closed if is_observed_day(report)]
    mean = sum(values) / len(values) if values else 0.0
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values)) if values else 0.0
    return {
        "points": [
            {name: report[name] for name in ("date", "total_s", "bad_s", "bad_ratio")}
            for report in reports
        ],
        "series": [
            {name: report[name] for name in ("date", "bad_total_s", "risk_level")}
            for report in reports
        ],
        "baseline": {
            "bad_total_s_mean": round(mean, 1),
            "bad_total_s_std": round(std, 1),
        },
        "trend": _trend_label(closed),
    }


def _trend_label(closed: list[dict]) -> str:
    window = closed[-6:]
    if len(window) < 6 or any(not is_observed_day(report) for report in window):
        return "stable"

    def observed_ratio(reports: list[dict]) -> float:
        return sum(report["bad_s"] for report in reports) / sum(report["total_s"] for report in reports)

    previous, recent = observed_ratio(window[:3]), observed_ratio(window[3:])
    if recent < previous * 0.9:
        return "improving"
    if recent > previous * 1.1:
        return "worsening"
    return "stable"
