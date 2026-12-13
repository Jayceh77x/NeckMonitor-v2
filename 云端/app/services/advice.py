import logging
from datetime import datetime, timedelta, timezone
from threading import Lock

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Advice
from app.config import settings
from app.services import stats
from app.services.deepseek_advice import choose_advice

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))
EVAL_WINDOW_DAYS = 7
NO_MONITORING_ADVICE = "今天还没有监测数据，请佩戴设备并保持连接，开始记录你的颈椎负荷。"
DEEPSEEK_ACTIONS = {
    "check_screen": "把常用屏幕调到接近平视的位置，减少反复低头。",
    "vary_posture": "工作间隙换个姿势，短暂起身活动。",
    "keep_habit": "维持便于平视的坐姿，注意定时活动。",
}
_deepseek_issue_lock = Lock()


def get_advice_data(db: Session, device_id: str) -> dict:
    permitted = {
        value.strip() for value in settings.deepseek_advice_device_ids.split(",") if value.strip()
    }
    use_deepseek = settings.posture_ai_mode == "deepseek" and device_id in permitted
    if use_deepseek:
        # The current deployment has one worker. Serialize first issuance to
        # avoid duplicate requests during overlapping browser refreshes.
        with _deepseek_issue_lock:
            return _get_or_issue_advice(db, device_id, use_deepseek=True)
    return _get_or_issue_advice(db, device_id)


def _get_or_issue_advice(db: Session, device_id: str, *, use_deepseek: bool = False) -> dict:
    _backfill_due(db, device_id)
    today = stats.today_cst()
    report = stats.get_daily_report(db, device_id, today)
    personal_baseline = stats.get_personal_baseline(db, device_id, today) if report["total_s"] else None
    pitch_threshold, baseline_mean = personal_baseline if personal_baseline is not None else (None, 0.0)

    today_start, _ = stats.day_bounds(today)
    start_utc = datetime.fromtimestamp(today_start, timezone.utc).replace(tzinfo=None)
    advice = db.execute(
        select(Advice)
        .where(Advice.device_id == device_id, Advice.created_at >= start_utc)
        .order_by(Advice.created_at.desc(), Advice.id.desc())
        .limit(1)
    ).scalars().first()
    if advice is not None:
        has_new_data = report["total_s"] > 0 and advice.advice_text == NO_MONITORING_ADVICE
        if not has_new_data or advice.feedback_at is not None:
            return _build_advice_data(advice, report, baseline_mean)

    text, level = _rule(report, pitch_threshold)
    if use_deepseek and report["total_s"] > 0:
        result = choose_advice(
            {
                "monitored_seconds": report["total_s"],
                "bad_posture_seconds": report["bad_total_s"],
            },
            DEEPSEEK_ACTIONS,
            key=settings.deepseek_api_key.get_secret_value().strip(),
            model=settings.deepseek_model.strip(),
        )
        if result["status"] == "deepseek":
            text += " DeepSeek 建议：" + result["text"]
        else:
            logger.info("DeepSeek advice unavailable: %s", result["status"])
            text += " 本条为规则建议，DeepSeek 建议暂不可用。"
    if advice is None:
        advice = Advice(device_id=device_id, effect_pct=None)
        db.add(advice)
    advice.advice_text = text
    advice.level = level
    db.commit()
    db.refresh(advice)
    return _build_advice_data(advice, report, baseline_mean)


def _backfill_due(db: Session, device_id: str) -> None:
    """评估窗口已到且 effect_pct 仍为 NULL 的历史建议，惰性回填（契约 §3.4：改善为正、恶化为负）。"""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    due = db.execute(
        select(Advice).where(
            Advice.device_id == device_id,
            Advice.effect_pct.is_(None),
            Advice.created_at <= now - timedelta(days=EVAL_WINDOW_DAYS),
        )
    ).scalars().all()
    changed = False
    for adv in due:
        if adv.created_at is None:
            continue
        issued = (adv.created_at + timedelta(hours=8)).date()
        if (stats.today_cst() - issued).days < EVAL_WINDOW_DAYS:
            continue
        adv.effect_pct = _evaluate_effect(db, adv.device_id, issued)
        changed = True
    if changed:
        try:
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("effect_pct 回填失败（不影响建议返回）")


def _evaluate_effect(db: Session, device_id: str, issued) -> int:
    before_days = [issued - timedelta(days=i) for i in range(1, EVAL_WINDOW_DAYS + 1)]
    after_days = [issued + timedelta(days=i) for i in range(1, EVAL_WINDOW_DAYS + 1)]
    before = _avg_bad_total_s(db, device_id, before_days)
    after = _avg_bad_total_s(db, device_id, after_days)
    if before <= 0:
        return 0
    return round((before - after) / before * 100)


def _avg_bad_total_s(db: Session, device_id: str, days: list) -> float:
    total = sum(stats.get_daily_report(db, device_id, d)["bad_total_s"] for d in days)
    return total / len(days)


def _build_advice_data(advice: Advice, report: dict, baseline_mean: float) -> dict:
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
        "effect_pct": advice.effect_pct,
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


def _rule(report: dict, pitch_threshold: float | None):
    ratio = report["bad_ratio"]
    total_s = report["total_s"]
    avg_pitch = report["avg_pitch"]

    if total_s == 0:
        return NO_MONITORING_ADVICE, 0

    pct = round(ratio * 100)
    level = stats.risk_level_of(ratio)
    if level == 3:
        text = f"今日不良姿态占比 {pct}%，已处于高风险区间。请立即休息 10 分钟，并把屏幕垫高至视线平齐。"
    elif level == 2:
        text = f"今日不良姿态占比 {pct}%，颈椎负荷偏高。建议每工作 45 分钟起身活动，并将显示器调整至平视高度。"
    elif level == 1:
        text = f"今日不良姿态占比 {pct}%，存在轻微负荷。建议保持定时提醒，注意及时回调坐姿。"
    else:
        text = f"今日不良姿态占比仅 {pct}%，保持得很好，请继续保持科学用颈习惯。"

    if pitch_threshold is not None and avg_pitch > pitch_threshold:
        text += (
            f" 今日平均俯仰角 {avg_pitch / 100:.1f}°，高于个人近期参考线"
            f" {pitch_threshold / 100:.1f}°。建议检查座椅高度与屏幕倾角。"
        )
    elif pitch_threshold is None and avg_pitch >= settings.advice_pitch_threshold:
        text += " 另外平均俯仰角偏大，建议检查座椅高度与屏幕倾角。"
    return text, level
