from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.deps import ApiResponse, fail, ok
from app.api.security import require_device_access
from app.schemas import EventCreate, EventIngestData, Resp
from app.services.ingest import IngestDeferred, IngestPersistenceError, ingest_event

router = APIRouter(prefix="/api/v1/events", tags=["事件补录"])


@router.post(
    "",
    summary="手动补录一条姿态事件",
    description="管理员/调试用：手动写入一条 posture_event，走与 IoTDA 上报相同的落库主流程（含去重与 Redis 状态更新）。",
    response_model=Resp[EventIngestData],
)
def create_event(request: Request, payload: EventCreate, resp: ApiResponse = Depends()):
    require_device_access(request, payload.device_id)
    try:
        result = ingest_event(resp.db, payload.device_id, payload.as_properties())
    except IngestDeferred:
        return JSONResponse(status_code=202, content=fail(5003, "事件已持久化到本地队列，待重放"))
    except IngestPersistenceError:
        return JSONResponse(status_code=503, content=fail(5003, "事件落库失败，请稍后重试"))
    if result.deduped:
        return ok(EventIngestData(event_id=None, deduped=True).model_dump())
    return ok(EventIngestData(event_id=result.event_id, deduped=False).model_dump())
