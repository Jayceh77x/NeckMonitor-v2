from datetime import date, datetime
from typing import Generic, List, Optional, TypeVar

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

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


class PostureProperties(BaseModel):
    ts: int = Field(ge=0)
    session_id: str = Field(pattern=r"^[0-9a-fA-F]{12}$")
    posture_class: int = Field(ge=0, le=3)
    bad_duration_s: int = Field(default=0, ge=0)
    pitch: int = 0
    roll: int = 0
    motion_var: int = 0
    battery: int = Field(default=255, ge=0, le=255)
    fw_ver: str = ""
    trigger: int = Field(default=2, ge=1, le=4)
    ts_valid: int = 0


class EventCreate(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    session_id: str = Field(pattern=r"^[0-9a-fA-F]{12}$")
    ts: int = Field(ge=0)
    posture_class: int = Field(ge=0, le=3)
    bad_duration_s: int = Field(default=0, ge=0)
    pitch: int = 0
    roll: int = 0
    motion_var: int = 0
    battery: int = Field(default=255, ge=0, le=255)
    fw_ver: str = ""
    trigger: int = Field(default=2, ge=1, le=4)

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