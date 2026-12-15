from datetime import date as date_cls

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from app.api.deps import ApiResponse, fail, ok
from app.cache import get_redis
from app.schemas import GroupItem, GroupOverviewData, Resp
from app.services import stats


router = APIRouter(prefix="/api/v1/group", tags=["群体视图"])


@router.get(
    "/overview",
    summary="当日有事件设备的不良占比排行（群体视图）",
    description="按 UTC+8 指定日期（默认今天）汇总当日有事件设备，按契约 §3.7 排序并附在线状态。监测时长为零或不良时长大于监测时长时，原始秒数仍可查看，比例和排名不应用于比较。",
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
            return JSONResponse(status_code=422, content=fail(1001, "日期格式应为 YYYY-MM-DD"))
    d = d or stats.today_cst()

    r = get_redis()
    reports = sorted(
        stats.get_group_reports(resp.db, d),
        key=lambda report: (-report["bad_ratio"], -report["bad_s"], report["device_id"]),
    )
    items = [
        GroupItem(
            rank=rank,
            device_id=report["device_id"],
            online=r.get(f"dev:online:{report['device_id']}") is not None,
            total_s=report["total_s"],
            bad_s=report["bad_s"],
            bad_ratio=report["bad_ratio"],
            avg_pitch=report["avg_pitch"],
        )
        for rank, report in enumerate(reports, 1)
    ]
    return ok(GroupOverviewData(date=d.isoformat(), items=items).model_dump())
