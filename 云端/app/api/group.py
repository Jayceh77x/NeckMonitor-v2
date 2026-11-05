from datetime import date as date_cls

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.deps import ApiResponse, ok
from app.cache import get_redis
from app.config import settings
from app.models import PostureEvent
from app.schemas import GroupItem, GroupOverviewData, Resp
from app.services import stats
from app.services.stats import BAD_CLASSES, day_bounds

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

    start_ts, end_ts = day_bounds(d)
    rows = resp.db.execute(
        select(
            PostureEvent.device_id,
            PostureEvent.posture_class,
            PostureEvent.pitch,
        )
        .where(PostureEvent.ts >= start_ts, PostureEvent.ts < end_ts)
    ).all()


    agg = {}
    for device_id, cls, pitch in rows:
        a = agg.setdefault(device_id, {"cnt": 0, "bad": 0, "pitch_sum": 0})
        a["cnt"] += 1
        a["pitch_sum"] += pitch or 0
        if cls in BAD_CLASSES:
            a["bad"] += 1

    r = get_redis()
    items = []
    for device_id, a in agg.items():
        total_s = a["cnt"] * settings.sample_interval_s
        bad_s = a["bad"] * settings.sample_interval_s
        items.append(GroupItem(
            rank=0,
            device_id=device_id,
            online=r.get(f"dev:online:{device_id}") is not None,
            total_s=total_s,
            bad_s=bad_s,
            bad_ratio=round(bad_s / total_s, 4) if total_s else 0.0,
            avg_pitch=round(a["pitch_sum"] / a["cnt"], 1) if a["cnt"] else 0.0,
        ))
    items.sort(key=lambda x: (x.bad_ratio, x.bad_s), reverse=True)
    for i, item in enumerate(items):
        item.rank = i + 1

    return ok(GroupOverviewData(date=d.isoformat(), items=[i.model_dump() for i in items]).model_dump())