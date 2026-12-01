import logging

from fastapi import APIRouter, Depends, Request

from app.api.deps import ApiResponse
from app.schemas import IoTDARequest, IoTDAResp, PostureProperties
from app.services.ingest import ingest_event

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/iotda", tags=["IoTDA 回调"])


@router.post(
    "/push",
    summary="IoTDA 平台推送回调（属性上报）",
    description="华为云 IoTDA 订阅推送的统一回调。平台只认 HTTP 200，任何内部错误都会被吞掉并仍返回 200，避免主机被平台拉黑。",
    response_model=IoTDAResp,
)
async def push(request: Request, resp: ApiResponse = Depends()):
    try:
        return await _handle_push(request, resp)
    except Exception:
        logger.exception("IoTDA 回调出现未预期异常，仍返回 200（事件走兜底队列）")
        return IoTDAResp(result_code=0)


async def _handle_push(request: Request, resp: ApiResponse) -> IoTDAResp:
    try:
        body = await request.json()
        push_req = IoTDARequest.model_validate(body)
    except Exception as exc:
        logger.warning("IoTDA 推送报文解析失败，已忽略: %s", exc)
        return IoTDAResp(result_code=0)

    header = push_req.notify_data.header
    device_id = header.device_id
    if not device_id:
        logger.warning("IoTDA 推送缺少 device_id，已忽略")
        return IoTDAResp(result_code=0)

    handled = 0
    for svc in push_req.notify_data.body.services:
        if svc.service_id != "posture" or not svc.properties:
            continue
        try:
            props = PostureProperties.model_validate(svc.properties)
        except Exception as exc:
            logger.warning("设备 %s 的 posture 属性校验失败，跳过该条: %s", device_id, exc)
            continue
        try:
            result = ingest_event(resp.db, device_id, props, product_id=header.product_id)
            if not result.deduped:
                handled += 1
        except Exception:
            logger.exception("设备 %s 事件落库失败（已入兜底队列）", device_id)

    return IoTDAResp(result_code=0)