from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import ApiResponse, fail, ok
from app.cache import get_redis
from app.models import Advice
from app.schemas import AdviceData, AdviceFeedback, Resp
from app.services.advice import build_advice_data, get_or_create_advice

router = APIRouter(prefix="/api/v1/advice", tags=["健康建议"])


@router.get(
    "",
    summary="获取设备当前的建议",
    description="先查库内当日建议（复用 Redis 日报缓存加速），没有则按规则即时生成一条并存库。",
    response_model=Resp[AdviceData],
)
def get_advice(
    device_id: str = Query(..., description="设备 ID"),
    resp: ApiResponse = Depends(),
):
    try:
        advice = get_or_create_advice(resp.db, device_id)
        return ok(AdviceData(**build_advice_data(resp.db, advice)).model_dump(mode="json"))
    except Exception:
        return fail(5004, "建议生成失败，请稍后重试")


@router.post(
    "/{advice_id}/feedback",
    summary="对建议提交反馈",
    description="写入 feedback_helpful / feedback_note / feedback_at，用于后续评估建议规则效果。",
    response_model=Resp,
)
def feedback(
    advice_id: int = Path(..., description="建议 ID"),
    payload: AdviceFeedback = ...,
    resp: ApiResponse = Depends(),
):
    advice = resp.db.get(Advice, advice_id)
    if advice is None:
        return fail(4004, "建议不存在或已被删除")
    try:
        advice.feedback_helpful = payload.feedback_helpful
        advice.feedback_note = payload.feedback_note
        advice.feedback_at = datetime.now(timezone.utc).replace(tzinfo=None)
        resp.db.commit()
        return ok({"id": advice.id, "feedback_helpful": advice.feedback_helpful})
    except Exception:
        resp.db.rollback()
        return fail(5005, "反馈写入失败，请稍后重试")