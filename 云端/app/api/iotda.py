import logging

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import ApiResponse
from app.api.security import require_iotda_callback, valid_device_id
from app.schemas import IoTDAPostureProperties, IoTDARequest, IoTDAResp, ServiceItem
from app.services.ingest import IngestDeferred, IngestPersistenceError, ingest_event

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/iotda", tags=["IoTDA 回调"])


@router.post(
    "/push",
    summary="IoTDA 平台推送回调（属性上报）",
    description="华为云 IoTDA 订阅推送回调。校验失败的上报项跳过，数据库异常时使用本地兜底。",
    response_model=IoTDAResp,
)
async def push(request: Request, resp: ApiResponse = Depends()):
    try:
        return await _handle_push(request, resp)
    except HTTPException:
        raise
    except Exception:
        logger.exception("IoTDA 回调出现未预期异常，无法确认全部事件已持久化")
        return IoTDAResp(result_code=0)


async def _handle_push(request: Request, resp: ApiResponse) -> IoTDAResp:
    try:
        body = await request.json()
        push_req = IoTDARequest.model_validate(body)
    except Exception as exc:
        logger.warning("IoTDA 推送报文解析失败，已忽略（%s）", type(exc).__name__)
        return IoTDAResp(result_code=0)

    header = push_req.notify_data.header
    device_id = header.device_id
    if device_id is None or not valid_device_id(device_id):
        logger.warning("IoTDA 推送的 device_id 无效，已忽略")
        return IoTDAResp(result_code=0)

    require_iotda_callback(request, device_id)
    for item in push_req.notify_data.body.services:
        try:
            svc = ServiceItem.model_validate(item)
            if svc.service_id != "posture":
                continue
            props = IoTDAPostureProperties.model_validate(svc.properties)
            props.validate_event_time(**svc.model_dump(include={"event_time"}, exclude_unset=True))
        except ValueError as exc:
            logger.warning("设备 %s 的 posture 属性校验失败，跳过该条（%s）", device_id, type(exc).__name__)
            continue
        try:
            ingest_event(resp.db, device_id, props, product_id=header.product_id,
                         clock_valid=props.ts_valid == 1,
                         raw_report={"header": header.model_dump(), "service": item})
        except (IngestDeferred, IngestPersistenceError):
            # The persistence layer records whether the local write was confirmed.
            continue

    return IoTDAResp(result_code=0)
