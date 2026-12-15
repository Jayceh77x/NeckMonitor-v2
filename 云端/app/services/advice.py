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
INCOMPARABLE_ADVICE = "今天已记录不良姿态时长，监测覆盖与增量无法比较，暂不评估占比或风险。"
NO_BASELINE_COMPARISON = "今日数据仍在累积，暂不与历史完整日比较。"
MODEL_PREFIX = " DeepSeek 建议："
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
    today = stats.today_cst()
    _backfill_due(db, device_id, today)
    report = stats.get_daily_report(db, device_id, today)
    can_assess = stats.report_is_comparable(report) and report["event_count"] > 0
    text, level = _rule(report)

    today_start, _ = stats.day_bounds(today)
    start_utc = datetime.fromtimestamp(today_start, timezone.utc).replace(tzinfo=None)
    advice = db.execute(
        select(Advice)
        .where(Advice.device_id == device_id, Advice.created_at >= start_utc)
        .order_by(Advice.created_at.desc(), Advice.id.desc())
        .limit(1)
    ).scalars().first()
    if advice is not None and (
        not can_assess or advice.advice_text not in (NO_MONITORING_ADVICE, INCOMPARABLE_ADVICE)
        or advice.feedback_at is not None
    ):
        # Keep the issuance ID and its feedback. Recompute the rule from
        # today's current evidence, and only reuse an approved model action.
        tail = advice.advice_text.partition(MODEL_PREFIX)[2]
        if can_assess and tail in DEEPSEEK_ACTIONS.values():
            text += MODEL_PREFIX + tail
        return _build_advice_data(advice, report, text, level)

    if use_deepseek and can_assess:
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
            text += MODEL_PREFIX + result["text"]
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
    return _build_advice_data(advice, report, text, level)


def backfill_all_due(db: Session, today) -> None:
    """Backfill every due device from the scheduler, without relying on a GET."""
    cutoff, _ = stats.day_bounds(today - timedelta(days=EVAL_WINDOW_DAYS))
    cutoff_utc = datetime.fromtimestamp(cutoff, timezone.utc).replace(tzinfo=None)
    device_ids = db.scalars(
        select(Advice.device_id).where(
            Advice.effect_pct.is_(None), Advice.created_at < cutoff_utc,
        ).distinct()
    ).all()
    for device_id in device_ids:
        _backfill_due(db, device_id, today)


def _backfill_due(db: Session, device_id: str, today) -> None:
    """评估窗口已到且 effect_pct 仍为 NULL 的历史建议，惰性回填（契约 §3.4：改善为正、恶化为负）。"""
    cutoff, _ = stats.day_bounds(today - timedelta(days=EVAL_WINDOW_DAYS))
    cutoff_utc = datetime.fromtimestamp(cutoff, timezone.utc).replace(tzinfo=None)
    due = db.execute(
        select(Advice).where(
            Advice.device_id == device_id,
            Advice.effect_pct.is_(None),
            Advice.created_at < cutoff_utc,
        )
    ).scalars().all()
    changed = False
    for adv in due:
        if adv.created_at is None:
            continue
        issued = (adv.created_at + timedelta(hours=8)).date()
        effect_pct = _evaluate_effect(db, adv.device_id, issued, today)
        if effect_pct is not None:
            adv.effect_pct = effect_pct
            changed = True
    if changed:
        try:
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("effect_pct 回填失败（不影响建议返回）")


def _evaluate_effect(db: Session, device_id: str, issued, today) -> int | None:
    window = timedelta(days=EVAL_WINDOW_DAYS)
    if today <= issued + window:
        return None
    reports = stats.get_daily_reports(db, device_id, issued - window, issued + window)
    before, after = reports[:EVAL_WINDOW_DAYS], reports[EVAL_WINDOW_DAYS + 1:]
    observed = before + after
    if not all(stats.is_observed_day(report) for report in observed):
        return None
    # The contract compares absolute seconds. Unequal monitoring exposure can
    # produce a change even when the share of poor posture is unchanged.
    if sum(r["total_s"] for r in before) != sum(r["total_s"] for r in after):
        return None
    before_bad, after_bad = (sum(r["bad_s"] for r in week) for week in (before, after))
    if before_bad <= 0:
        return None
    return round((before_bad - after_bad) / before_bad * 100)


def _build_advice_data(advice: Advice, report: dict, text: str, level: int) -> dict:

    issued_at = None
    if advice.created_at is not None:
        issued_at = advice.created_at.replace(tzinfo=timezone.utc).astimezone(CST).isoformat(timespec="seconds")

    return {
        "id": advice.id,
        "device_id": advice.device_id,
        "advice_text": text,
        "level": level,
        "effect_pct": advice.effect_pct,
        "created_at": advice.created_at,
        "feedback_helpful": advice.feedback_helpful,
        "feedback_note": advice.feedback_note,
        "feedback_at": advice.feedback_at,
        "advice_id": advice.id,
        "issued_at": issued_at,
        "advice_type": "posture_reminder",
        "content": text,
        "evidence": {
            "worst_hour": report["worst_hour"],
            "baseline_deviation_pct": 0.0,
        },
        "eval_window_days": 7,
    }


def _rule(report: dict) -> tuple[str, int]:
    if report["bad_s"] > report["total_s"]:
        return INCOMPARABLE_ADVICE, 0
    if not stats.report_is_comparable(report) or not report["event_count"]:
        return NO_MONITORING_ADVICE, 0

    pct = round(report["bad_s"] / report["total_s"] * 100, 2)
    level = report["risk_level"]
    if level == 3:
        text = "当前已记录时段达到高风险分档。请休息 10 分钟，并把屏幕垫高至视线平齐。"
    elif level == 2:
        text = "当前已记录时段达到预警分档。建议每工作 45 分钟起身活动，并将显示器调整至平视高度。"
    elif level == 1:
        text = "当前已记录时段达到关注分档。建议保持定时提醒，注意及时调整坐姿。"
    else:
        text = "可继续保持定时活动和便于平视的坐姿。"

    return f"截至当前，已记录时段的不良姿态占比为 {pct:g}%。{text}{NO_BASELINE_COMPARISON}", level
