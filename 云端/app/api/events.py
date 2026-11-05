from fastapi import APIRouter, Depends

from app.api.deps import ApiResponse, fail, ok
from app.schemas import EventCreate, EventIngestData, Resp
from app.services.ingest import ingest_event

router = APIRouter(prefix="/api/v1/events", tags=["事件补录"])


@router.post(
    "",
    summary="手动补录一条姿态事件",
    description="管理员/调试用：手动写入一条 posture_event，走与 IoTDA 上报相同的落库主流程（含去重与 Redis 状态更新）。",
    response_model=Resp[EventIngestData],
)
def create_event(payload: EventCreate, resp: ApiResponse = Depends()):
    try:
        result = ingest_event(resp.db, payload.device_id, payload.as_properties())
    except Exception:
        return fail(5003, "事件落库失败，已进入兜底队列，稍后会自动补写")
    if result.deduped:
        return ok(EventIngestData(event_id=None, deduped=True).model_dump())
    return ok(EventIngestData(event_id=result.event_id, deduped=False).model_dump())