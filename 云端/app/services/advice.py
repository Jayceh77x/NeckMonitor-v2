import logging
from datetime import timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Advice
from app.services import stats

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))


def get_or_create_advice(db: Session, device_id: str) -> Advice:
    latest = db.execute(
        select(Advice)
        .where(Advice.device_id == device_id)
        .order_by(Advice.created_at.desc(), Advice.id.desc())
    ).scalars().first()
    today = stats.today_cst()
    if latest is not None and latest.created_at is not None:
        if (latest.created_at + timedelta(hours=8)).date() >= today:
            return latest

    report = stats.get_daily_report(db, device_id, today)
    text, level, effect = _rule(report)
    advice = Advice(device_id=device_id, advice_text=text, level=level, effect_pct=effect)
    db.add(advice)
    db.commit()
    db.refresh(advice)
    return advice


def build_advice_data(db: Session, advice: Advice) -> dict:
    today = stats.today_cst()
    report = stats.get_daily_report(db, advice.device_id, today)
    baseline = stats.get_trend(db, advice.device_id, 7)["baseline"]
    baseline_mean = baseline["bad_total_s_mean"]
    if baseline_mean > 0:
        deviation_pct = round((report["bad_total_s"] - baseline_mean) / baseline_mean * 100, 1)
    else:
        deviation_pct = 0.0

    issued_at = None
    if advice.created_at is not None:
        issued_at = advice.created_at.replace(tzinfo=timezone.utc).astimezone(CST).isoformat(timespec="seconds")

    return {
        "id": advice.id,
        "device_id": advice.device_id,
        "advice_text": advice.advice_text,
        "level": advice.level,
        "effect_pct": None,
        "created_at": advice.created_at,
        "feedback_helpful": advice.feedback_helpful,
        "feedback_note": advice.feedback_note,
        "feedback_at": advice.feedback_at,
        "advice_id": advice.id,
        "issued_at": issued_at,
        "advice_type": "posture_reminder",
        "content": advice.advice_text,
        "evidence": {
            "worst_hour": report["worst_hour"],
            "baseline_deviation_pct": deviation_pct,
        },
        "eval_window_days": 7,
    }


def _rule(report: dict):
    ratio = report["bad_ratio"]
    total_s = report["total_s"]
    avg_pitch = report["avg_pitch"]

    if total_s == 0:
        return ("今天还没有监测数据，请佩戴设备并保持连接，开始记录你的颈椎负荷。", 0, 0)

    pct = round(ratio * 100)
    if ratio >= 0.5:
        text = f"今日不良姿态占比 {pct}%，已处于高风险区间。请立即休息 10 分钟，并把屏幕垫高至视线平齐。"
        level, effect = 3, 35
    elif ratio >= 0.3:
        text = f"今日不良姿态占比 {pct}%，颈椎负荷偏高。建议每工作 45 分钟起身活动，并将显示器调整至平视高度。"
        level, effect = 2, 25
    elif ratio >= 0.15:
        text = f"今日不良姿态占比 {pct}%，存在轻微负荷。建议保持定时提醒，注意及时回调坐姿。"
        level, effect = 1, 15
    else:
        text = f"今日不良姿态占比仅 {pct}%，保持得很好，请继续保持科学用颈习惯。"
        level, effect = 0, 5

    if avg_pitch >= 3000:
        text += " 另外平均俯仰角偏大，建议检查座椅高度与屏幕倾角。"
        effect = min(40, effect + 5)
    return text, level, effect