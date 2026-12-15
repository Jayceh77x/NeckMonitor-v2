from datetime import date

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import ApiResponse, fail, ok
from app.api.security import require_device_access
from app.schemas import DailyReportData, Resp, TrendData
from app.services import stats

router = APIRouter(prefix="/api/v1/report", tags=["统计报表"])


@router.get(
    "/daily",
    summary="查询单设备某日颈椎负荷日报",
    description="返回总时长、不良时长、不良占比、平均俯仰/横滚角，以及按 UTC+8 切分的 24 小时分布。date 缺省取 UTC+8 今天。",
    response_model=Resp[DailyReportData],
)
def daily_report(
    request: Request,
    device_id: str = Query(..., description="设备 ID"),
    date_str: date | None = Query(None, alias="date", description="日期 YYYY-MM-DD，缺省为 UTC+8 今天"),
    resp: ApiResponse = Depends(),
):
    require_device_access(request, device_id)
    d = date_str or stats.today_cst()
    try:
        report = stats.get_daily_report(resp.db, device_id, d)
        return ok(report)
    except Exception:
        return fail(5001, "日报生成失败，请稍后重试")


@router.get(
    "/trend",
    summary="查询单设备近 N 天不良占比趋势",
    description="按 UTC+8 自然日返回逐天的 bad_ratio 序列，默认 7 天。",
    response_model=Resp[TrendData],
)
def trend(
    request: Request,
    device_id: str = Query(..., description="设备 ID"),
    days: int = Query(7, ge=1, le=90, description="趋势天数"),
    resp: ApiResponse = Depends(),
):
    require_device_access(request, device_id)
    try:
        data = stats.get_trend(resp.db, device_id, days)
        return ok(TrendData(device_id=device_id, days=days, **data).model_dump())
    except Exception:
        return fail(5002, "趋势生成失败，请稍后重试")
