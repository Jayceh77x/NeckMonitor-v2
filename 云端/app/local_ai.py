"""Run an isolated local AI preview, e.g. python -m app.local_ai --demo."""
import argparse
import asyncio
import csv
import logging
import os
import sqlite3
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime, timedelta
from pathlib import Path
from time import time
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.deps import ok
from app.models import PostureEvent
from app.services import stats
from app.services.local_ai import LocalAI

logger = logging.getLogger(__name__)
PREFIX = "/api/local/ai/{device_id}"
DEMO_DEVICE = "sim-001"


class AnalysisRequest(BaseModel):
    kind: Literal["session", "anomaly", "daily"]
    start_ts: int
    end_ts: int


def make_app(service, *, schedule=False, allowed_origins=("http://127.0.0.1:5175", "http://localhost:5175")):
    @asynccontextmanager
    async def lifespan(app):
        async def schedule_loop():
            while True:
                try:
                    await asyncio.to_thread(service.tick, int(time()))
                except Exception:
                    logger.exception("本机分析任务失败")
                await asyncio.sleep(15)

        task = asyncio.create_task(schedule_loop()) if schedule else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            engine.dispose()

    app = FastAPI(title="挂脖终端本机分析预览", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
    engine = create_engine(
        "sqlite+pysqlite://",
        creator=lambda: sqlite3.connect(service.source.as_uri() + "?mode=ro", uri=True),
        poolclass=NullPool,
    )

    def ensure_device(device):
        if device not in service.devices:
            raise HTTPException(404, "设备不在本机预览列表")

    @app.get(PREFIX + "/reports")
    def reports(device_id: str):
        ensure_device(device_id)
        return ok({"reports": service.reports(device_id, int(time())), "model_mode": service.mode})

    @app.post(PREFIX + "/analyze")
    def analyze(device_id: str, payload: AnalysisRequest, request: Request):
        ensure_device(device_id)
        origin = request.headers.get("origin")
        if request.headers.get("x-local-ai") != "1" or (
                origin and origin not in allowed_origins):
            raise HTTPException(403, "仅允许本机分析预览提交")
        now = int(time())
        start, end = payload.start_ts, payload.end_ts
        limit = {"session": 86400, "anomaly": 1800, "daily": 86400}[payload.kind]
        if not 946684800 <= start < end <= now + 60 or end - start > limit:
            raise HTTPException(422, "所选窗口超出允许范围")
        return ok(service.analyze(device_id, payload.kind, start, end, now))

    @app.get(PREFIX + "/baseline")
    def baseline(device_id: str, intervention_date: date | None = None):
        ensure_device(device_id)
        return ok(service.baseline(device_id, stats.today_cst(), intervention_date))

    @app.get("/api/v1/report/daily")
    def daily(device_id: str, day: date | None = Query(None, alias="date")):
        ensure_device(device_id)
        with Session(engine) as db:
            return ok(stats.get_daily_report(db, device_id, day or stats.today_cst(), persist=False))

    @app.get("/api/v1/report/trend")
    def trend(device_id: str, days: int = Query(7, ge=1, le=30)):
        ensure_device(device_id)
        with Session(engine) as db:
            data = stats.get_trend(db, device_id, days, persist=False)
        return ok(dict(data, device_id=device_id, days=days))

    @app.get("/api/v1/device/{device_id}/status")
    def status(device_id: str):
        ensure_device(device_id)
        now = int(time())
        rows = service.rows(device_id, now - 30 * 86400, now + 1)
        latest = rows[-1] if rows else None
        return ok({
            "device_id": device_id, "online": False, "session": None,
            "fw_ver": latest["fw_ver"] if latest else None,
            "latest_ts": latest["ts"] if latest else None,
            "battery": latest["battery"] if latest else None,
            "latest_posture_class": latest["posture_class"] if latest else None,
            "last_seen": datetime.fromtimestamp(latest["ts"], stats.CST).isoformat() if latest else None,
        })

    @app.get("/api/v1/group/overview")
    def group(day: date | None = Query(None, alias="date")):
        day = day or stats.today_cst()
        with Session(engine) as db:
            rows = [stats.get_daily_report(db, device, day, persist=False) for device in sorted(service.devices)]
        rows.sort(key=lambda row: (row["bad_ratio"], row["bad_s"]), reverse=True)
        items = [
            dict({key: row[key] for key in ("device_id", "total_s", "bad_s", "bad_ratio", "avg_pitch")},
                 online=False, rank=rank)
            for rank, row in enumerate((row for row in rows if row["event_count"]), 1)
        ]
        return ok({"date": day.isoformat(), "items": items})

    return app


def seed_demo(path, now):
    """Create only synthetic events in a dedicated preview database."""
    engine = create_engine("sqlite:///" + str(path.as_posix()))
    PostureEvent.__table__.create(engine, checkfirst=True)
    instant = datetime.fromtimestamp(now, stats.CST)
    midnight, _ = stats.day_bounds(instant.date())
    with Session(engine) as db:
        for day in range(15):
            start = min(midnight - day * 86400 + 28800, now - 45 * 60)
            episode = f"p{start}"
            for tick in range(41):
                ts = start + tick * 60
                posture = 3 if tick == 40 else (2 if tick % (6 if day < 6 else 4) == 3 else 0)
                db.add(PostureEvent(
                    device_id=DEMO_DEVICE, session_id=episode, ts=ts, posture_class=posture,
                    bad_duration_s=18 if posture == 2 else 0, pitch=3400 if posture == 2 else 300 + day * 12,
                    roll=0, motion_var=0, battery=80, fw_ver="synthetic-preview", trigger=1,
                ))
        db.commit()
    engine.dispose()


def import_events(path, event_file, devices):
    """Import an explicit CSV export into a new, separate local snapshot."""
    with event_file.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    events = []
    identities = set()
    for row in rows:
        if row["device_id"] not in devices:
            raise ValueError("CSV contains a device outside the explicit allowlist")
        fields = {name: int(row[name]) for name in
                  ("ts", "bad_duration_s", "pitch", "roll", "motion_var", "battery")}
        trigger, posture = int(row["trigger_type"]), row["posture_class"]
        identity = (row["device_id"], fields["ts"])
        if identity in identities or not 946684800 <= fields["ts"] <= int(time()) + 60:
            raise ValueError("CSV contains a duplicate or invalid event timestamp")
        if trigger not in (1, 2, 3, 4) or posture not in ("", "0", "1", "2", "3"):
            raise ValueError("CSV contains an unsupported trigger or posture class")
        identities.add(identity)
        events.append(PostureEvent(device_id=row["device_id"], session_id=row["session_id"] or None,
                                   posture_class=int(posture) if posture else None, fw_ver=row["fw_ver"] or None,
                                   trigger=trigger, **fields))
    if not events:
        raise ValueError("CSV did not contain any event rows")
    with path.open("xb"):
        pass
    engine = create_engine("sqlite:///" + str(path.as_posix()))
    try:
        PostureEvent.__table__.create(engine)
        with Session(engine) as db:
            db.add_all(events)
            db.commit()
    except Exception:
        engine.dispose()
        path.unlink()
        raise
    finally:
        engine.dispose()


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--store", type=Path)
    parser.add_argument("--device", action="append", default=[])
    parser.add_argument("--schedule", action="store_true")
    parser.add_argument("--allow-automatic-model", action="store_true")
    parser.add_argument("--import-events", type=Path, help="Create a new --source from an explicit CSV export")
    parser.add_argument("--import-only", action="store_true", help="Import CSV without starting the service")
    parser.add_argument("--port", type=int, default=8803)
    parser.add_argument("--mode", choices=("off", "simulate", "deepseek"), default="off")
    parser.add_argument("--verified-firmware", default="")
    args = parser.parse_args()
    if args.import_only and (not args.import_events or args.demo):
        parser.error("--import-only requires --import-events with a local --source")
    if not args.import_only and args.store is None:
        parser.error("--store is required when starting the service")
    now = int(time())
    if args.demo:
        if args.source or args.import_events or args.mode == "deepseek":
            parser.error("demo uses generated synthetic data and cannot enable DeepSeek")
        source = args.store.with_name(f"{args.store.stem}-demo-{now}.sqlite3")
        devices, mode = {DEMO_DEVICE}, "simulate"
        source.parent.mkdir(parents=True, exist_ok=True)
        with source.open("xb"):
            pass
        seed_demo(source, now)
    elif args.source and args.device:
        source, devices, mode = args.source, set(args.device), args.mode
    else:
        parser.error("provide --demo or a local SQLite --source and --device")
    if mode == "deepseek" and (not args.verified_firmware or not os.environ.get("LOCAL_AI_DEEPSEEK_KEY")):
        parser.error("DeepSeek requires verified firmware and a process-only LOCAL_AI_DEEPSEEK_KEY")
    if args.allow_automatic_model and (mode != "deepseek" or not args.schedule):
        parser.error("Automatic model access requires --schedule and --mode deepseek")
    if args.import_events:
        if args.store is not None and source.resolve() == args.store.resolve():
            parser.error("Source and report store must use separate files")
        try:
            import_events(source, args.import_events, devices)
        except (OSError, ValueError, TypeError, KeyError) as error:
            parser.error(f"Invalid event export: {error}")
    if args.import_only:
        return
    args.store.parent.mkdir(parents=True, exist_ok=True)
    service = LocalAI(source, args.store, mode, devices, args.verified_firmware,
                      automatic_model=args.allow_automatic_model)
    if args.demo:
        rows = service.rows(DEMO_DEVICE, now - 86400, now + 1)
        ts = rows[-1]["ts"] if rows else now
        print(f"合成夹具 {DEMO_DEVICE} 北京时间 {datetime.fromtimestamp(ts - 2400, stats.CST):%F %T}"
              f" 至 {datetime.fromtimestamp(ts + 1, stats.CST):%F %T}", flush=True)
        service.analyze(DEMO_DEVICE, "session", ts - 2400, ts + 1, now)
        service.analyze(DEMO_DEVICE, "anomaly", ts - 300, ts + 1, now)
    uvicorn.run(make_app(service, schedule=args.schedule), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
