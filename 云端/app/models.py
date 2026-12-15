from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

ROW_ID = BigInteger().with_variant(Integer(), "sqlite")
DEVICE_ID = String(64).with_variant(
    VARCHAR(64, charset="utf8mb4", collation="utf8mb4_0900_bin"), "mysql",
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AppUser(Base):
    __tablename__ = "app_user"

    id: Mapped[int] = mapped_column(ROW_ID, primary_key=True, autoincrement=True)
    open_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    nickname: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Device(Base):
    __tablename__ = "device"

    device_id: Mapped[str] = mapped_column(DEVICE_ID, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(ROW_ID, nullable=True, index=True)
    product_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    fw_ver: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PostureEvent(Base):
    __tablename__ = "posture_event"

    id: Mapped[int] = mapped_column(ROW_ID, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(DEVICE_ID)
    session_id: Mapped[Optional[str]] = mapped_column(String(12), nullable=True)
    ts: Mapped[int] = mapped_column(Integer)
    posture_class: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    bad_duration_s: Mapped[int] = mapped_column(Integer, default=0)
    pitch: Mapped[int] = mapped_column(Integer)
    roll: Mapped[int] = mapped_column(Integer)
    motion_var: Mapped[int] = mapped_column(Integer)
    battery: Mapped[int] = mapped_column(SmallInteger)
    fw_ver: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    trigger: Mapped[int] = mapped_column("trigger_type", SmallInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (
        Index("ix_posture_event_device_ts", "device_id", "ts"),
        Index("ix_posture_event_device_session_ts", "device_id", "session_id", "ts"),
        Index("ix_posture_event_ts_device", "ts", "device_id"),
        UniqueConstraint("device_id", "ts", name="uq_posture_event_device_ts"),
    )


class DailyStat(Base):
    __tablename__ = "daily_stat"

    id: Mapped[int] = mapped_column(ROW_ID, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(DEVICE_ID)
    stat_date: Mapped[date] = mapped_column(Date)
    total_s: Mapped[int] = mapped_column(Integer, default=0)
    bad_s: Mapped[int] = mapped_column(Integer, default=0)
    bad_ratio: Mapped[float] = mapped_column(Float, default=0.0)
    avg_pitch: Mapped[float] = mapped_column(Float, default=0.0)
    avg_roll: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    __table_args__ = (UniqueConstraint("device_id", "stat_date", name="uq_daily_stat_device_date"),)


class Advice(Base):
    __tablename__ = "advice"

    id: Mapped[int] = mapped_column(ROW_ID, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(DEVICE_ID, index=True)
    advice_text: Mapped[str] = mapped_column(String(512))
    level: Mapped[int] = mapped_column(Integer, default=0)
    effect_pct: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    feedback_helpful: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    feedback_note: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    feedback_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
