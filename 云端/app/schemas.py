from datetime import date, datetime
from typing import Generic, List, Optional, TypeVar

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

T = TypeVar("T")


class Resp(BaseModel, Generic[T]):
    code: int = 0
    msg: str = "ok"
    data: Optional[T] = None


def ok(data=None) -> dict:
    return {"code": 0, "msg": "ok", "data": data}


def fail(code: int, msg: str) -> dict:
    return {"code": code, "msg": msg, "data": None}



class IoTDAResp(BaseModel):
    result_code: int = 0


class PushHeader(BaseModel):
    device_id: Optional[str] = None
    product_id: Optional[str] = None


class ServiceItem(BaseModel):
    service_id: Optional[str] = None
    properties: Optional[dict] = None
    event_time: Optional[str] = None


class NotifyBody(BaseModel):
    services: List[ServiceItem] = Field(default_factory=list)


class NotifyData(BaseModel):
    header: PushHeader = Field(default_factory=PushHeader)
    body: NotifyBody = Field(default_factory=NotifyBody)


class IoTDARequest(BaseModel):
    resource: Optional[str] = None
    event: Optional[str] = None
    event_time: Optional[str] = None
    notify_data: NotifyData = Field(default_factory=NotifyData)


class PostureFieldsMixin(BaseModel):
    """session_id / posture_class 按 trigger 条件必填：trigger=3（每日基线）可省略。"""

    session_id: Optional[str] = Field(default=None, pattern=r"^[0-9a-fA-F]{12}$")
    posture_class: Optional[int] = Field(default=None, ge=0, le=3)
    trigger: int = Field(default=2, ge=1, le=4)

    @model_validator(mode="after")
    def _check_baseline_fields(self):
        if self.trigger != 3:
            if not self.session_id:
                raise ValueError("trigger != 3 时 session_id 必填（12 位 hex）")
            if self.posture_class is None:
                raise ValueError("trigger != 3 时 posture_class 必填（0/1/2/3）")
        return self


class PostureMetricsMixin(BaseModel):
    """契约 §1.4 数值范围：单位与取值一个都不能放宽，否则脏数据会直接进库。"""

    ts: int = Field(ge=0, le=2147483647)
    bad_duration_s: int = Field(default=0, ge=0, le=65535)
    pitch: int = Field(default=0, ge=-18000, le=18000)
    roll: int = Field(default=0, ge=-18000, le=18000)
    motion_var: int = Field(default=0, ge=0, le=32767)
    battery: int = Field(default=255, ge=0, le=255)
    fw_ver: str = Field(default="", max_length=16)

    @field_validator("battery")
    @classmethod
    def _check_battery(cls, v: int) -> int:
        if not (0 <= v <= 100 or v == 255):
            raise ValueError("battery 只能取 0–100 或 255（未测量）")
        return v


class PostureProperties(PostureFieldsMixin, PostureMetricsMixin):
    ts_valid: int = Field(default=0, ge=0, le=1)


class EventCreate(PostureFieldsMixin, PostureMetricsMixin):
    device_id: str = Field(min_length=1, max_length=64)

    def as_properties(self) -> "PostureProperties":
        return PostureProperties.model_validate(self.model_dump(exclude={"device_id"}))


class AdviceFeedback(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    feedback_helpful: int = Field(
        ge=0,
        le=1,
        validation_alias=AliasChoices("feedback_helpful", "helpful"),
    )
    feedback_note: Optional[str] = Field(
        default=None,
        max_length=255,
        validation_alias=AliasChoices("feedback_note", "note"),
    )


class EventIngestData(BaseModel):
    event_id: Optional[int] = None
    deduped: bool = False


class HourBucket(BaseModel):
    hour: int
    total_s: int = 0
    bad_s: int = 0
    bad_ratio: float = 0.0
    count: int = 0


class DailyReportData(BaseModel):
    device_id: str
    date: str
    total_s: int = 0
    bad_s: int = 0
    bad_ratio: float = 0.0
    avg_pitch: float = 0.0
    avg_roll: float = 0.0
    hourly: List[HourBucket] = Field(default_factory=lambda: [HourBucket(hour=h) for h in range(24)])
    event_count: int = 0
    bad_total_s: int = 0
    session_cnt: int = 0
    worst_hour: Optional[int] = None
    risk_level: int = 0


class TrendPoint(BaseModel):
    date: str
    total_s: int = 0
    bad_s: int = 0
    bad_ratio: float = 0.0


class TrendSeriesPoint(BaseModel):
    date: str
    bad_total_s: int = 0
    risk_level: int = 0


class TrendBaseline(BaseModel):
    bad_total_s_mean: float = 0.0
    bad_total_s_std: float = 0.0


class TrendData(BaseModel):
    device_id: str
    days: int
    points: List[TrendPoint] = Field(default_factory=list)
    series: List[TrendSeriesPoint] = Field(default_factory=list)
    baseline: TrendBaseline = Field(default_factory=TrendBaseline)
    trend: str = "stable"


class AdviceEvidence(BaseModel):
    worst_hour: Optional[int] = None
    baseline_deviation_pct: float = 0.0


class AdviceData(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    advice_text: str
    level: int
    effect_pct: Optional[int] = None
    created_at: Optional[datetime] = None
    feedback_helpful: Optional[int] = None
    feedback_note: Optional[str] = None
    feedback_at: Optional[datetime] = None
    advice_id: int = 0
    issued_at: Optional[str] = None
    advice_type: str = "posture_reminder"
    content: str = ""
    evidence: AdviceEvidence = Field(default_factory=AdviceEvidence)
    eval_window_days: int = 7


class SessionInfo(BaseModel):
    session_id: Optional[str] = None
    bad_duration_s: Optional[int] = None
    started_at: Optional[str] = None


class DeviceStatusData(BaseModel):
    device_id: str
    online: bool = False
    last_seen_at: Optional[datetime] = None
    last_seen: Optional[str] = None
    fw_ver: Optional[str] = None
    battery: Optional[int] = None
    latest_posture_class: Optional[int] = None
    latest_ts: Optional[int] = None
    session: Optional[SessionInfo] = None


class GroupItem(BaseModel):
    rank: int
    device_id: str
    online: bool = False
    total_s: int = 0
    bad_s: int = 0
    bad_ratio: float = 0.0
    avg_pitch: float = 0.0


class GroupOverviewData(BaseModel):
    date: str
    items: List[GroupItem] = Field(default_factory=list)