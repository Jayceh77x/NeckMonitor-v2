from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy import select

from app.api.deps import ApiResponse, ok
from app.api.security import require_device_access
from app.cache import get_redis
from app.models import Device, PostureEvent
from app.schemas import DeviceStatusData, Resp, SessionInfo

router = APIRouter(prefix="/api/v1/device", tags=["设备"])

CST = timezone(timedelta(hours=8))


@router.get(
    "/{device_id}/status",
    summary="查询设备在线状态与当前会话",
    description="在线判定读 Redis dev:online:{device_id}；当前会话读 sess:cur:{device_id}；同时返回库内最近一次上报的基础信息。",
    response_model=Resp[DeviceStatusData],
)
def device_status(request: Request, device_id: str = Path(..., description="设备 ID"),
                  resp: ApiResponse = Depends()):
    require_device_access(request, device_id)
    r = get_redis()
    online = r.get(f"dev:online:{device_id}") is not None

    device = resp.db.get(Device, device_id)
    latest = resp.db.execute(
        select(PostureEvent)
        .where(PostureEvent.device_id == device_id)
        .order_by(PostureEvent.ts.desc())
        .limit(1)
    ).scalars().first()

    sess_raw = r.hget_all(f"sess:cur:{device_id}")
    session = None
    if sess_raw.get("session_id"):
        bad_s = sess_raw.get("bad_duration_s")
        session = SessionInfo(
            session_id=sess_raw.get("session_id"),
            bad_duration_s=int(bad_s) if bad_s is not None and bad_s.lstrip("-").isdigit() else None,
            started_at=sess_raw.get("started_at"),
        )

    last_seen_at = device.last_seen_at if device else None
    last_seen = None
    if last_seen_at is not None:
        last_seen = last_seen_at.replace(tzinfo=timezone.utc).astimezone(CST).isoformat(timespec="seconds")

    data = DeviceStatusData(
        device_id=device_id,
        online=online,
        last_seen_at=last_seen_at,
        last_seen=last_seen,
        fw_ver=device.fw_ver if device else None,
        battery=latest.battery if latest else None,
        latest_posture_class=latest.posture_class if latest else None,
        latest_ts=latest.ts if latest else None,
        session=session,
    )
    return ok(data.model_dump(mode="json"))
