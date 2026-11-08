from datetime import date as date_cls

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.deps import ApiResponse, ok
from app.cache import get_redis
from app.models import Device
from app.schemas import GroupItem, GroupOverviewData, Resp
from app.services import stats


router = APIRouter(prefix="/api/v1/group", tags=["群体视图"])


@router.get(
    "/overview",
    summary="所有设备的不良占比排行（群体视图）",
    description="按 UTC+8 指定日期（默认今天）汇总每台设备的不良占比并降序排行，附在线状态。",
    response_model=Resp[GroupOverviewData],
)
def group_overview(
    date_str: str = Query(None, alias="date", description="日期 YYYY-MM-DD，缺省为 UTC+8 今天"),
    resp: ApiResponse = Depends(),
):
    d = None
    if date_str:
        try:
            d = date_cls.fromisoformat(date_str)
        except ValueError:
            d = None
    d = d or stats.today_cst()

    device_ids = resp.db.execute(select(Device.device_id)).scalars().all()

    r = get_redis()
    items = []
    for device_id in device_ids:
        report = stats.get_daily_report(resp.db, device_id, d)
        items.append(GroupItem(
            rank=0,
            device_id=device_id,
            online=r.get(f"dev:online:{device_id}") is not None,
            total_s=report["total_s"],
            bad_s=report["bad_s"],
            bad_ratio=report["bad_ratio"],
            avg_pitch=report["avg_pitch"],
        ))
    items.sort(key=lambda x: (x.bad_ratio, x.bad_s), reverse=True)
    for i, item in enumerate(items):
        item.rank = i + 1

    return ok(GroupOverviewData(date=d.isoformat(), items=[i.model_dump() for i in items]).model_dump())