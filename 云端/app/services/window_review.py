"""Evidence for a bounded event query. Only this explicit CLI can call the model."""

import argparse
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import PostureEvent
from app.services.deepseek_advice import choose_advice


MAX_ROWS = 240
MAX_MINUTES = 30
CST = timezone(timedelta(hours=8))
ACTIONS = {
    "check_screen": "把常用屏幕调到接近平视的位置。",
    "vary_posture": "工作间隙换个姿势，短暂起身活动。",
}


def query_events(db, device, start, end):
    return db.scalars(
        select(PostureEvent).where(
            PostureEvent.device_id == device, PostureEvent.ts >= start, PostureEvent.ts < end,
        ).order_by(PostureEvent.ts).limit(MAX_ROWS + 1)
    ).all()


def parse_time(value):
    text = datetime.fromisoformat(value)
    if text.tzinfo is not None or text.microsecond or not 2000 <= text.year <= 2100 or "T" not in value:
        raise ValueError("Expected a local date and time with second precision")
    return int(text.replace(tzinfo=CST).timestamp())


def digest_window(device, start, end, events):
    rows = [
        [e.ts, e.session_id, e.posture_class, e.bad_duration_s, e.pitch, e.roll, e.motion_var, e.trigger, e.fw_ver]
        for e in events
    ]
    return hashlib.sha256(json.dumps([device, start, end, rows]).encode()).hexdigest()


def verified_summary(events, verified_firmware):
    if not events or len(events) > MAX_ROWS:
        raise ValueError("empty or over-limit event window")
    if not verified_firmware or any(
        not e.fw_ver or e.fw_ver != verified_firmware or
        any(tag in e.fw_ver.lower() for tag in ("bench", "mock", "demo", "sim", "test", "fixture", "synthetic"))
        for e in events
    ):
        raise ValueError("missing, mismatched or bench/demo firmware")
    eligible = [e for e in events if e.trigger != 3 and e.posture_class in (0, 1, 2)]
    if not eligible or any(not e.session_id or e.bad_duration_s < 0 for e in eligible):
        raise ValueError("no eligible wear reports or missing session evidence")
    if any(e.trigger not in (1, 2, 3, 4) or (e.trigger != 3 and e.posture_class not in (0, 1, 2, 3))
           for e in events):
        raise ValueError("invalid trigger or unknown posture")
    return {"bad_increment_s": sum(min(e.bad_duration_s, 60) for e in eligible if e.posture_class in (1, 2))}


def allowed_devices():
    return sorted({value.strip() for value in settings.session_review_device_ids.split(",") if value.strip()})


def read_evidence(digest):
    if not settings.session_review_evidence_dir:
        return None
    try:
        path = Path(settings.session_review_evidence_dir) / f"{digest}.json"
        if path.stat().st_size > 8192:
            return None
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("digest") != digest or result.get("source") != "operator_verified_device":
            return None
        summary, advice = result["summary"], result["advice"]
        if type(summary["bad_increment_s"]) is not int or not 0 <= summary["bad_increment_s"] <= MAX_ROWS * 60:
            return None
        if advice["status"] == "deepseek" and advice.get("text") not in ACTIONS.values():
            return None
        return summary, advice
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device")
    parser.add_argument("start", help="Beijing local datetime, inclusive")
    parser.add_argument("end", help="Beijing local datetime, exclusive")
    parser.add_argument("--verified-firmware", required=True)
    parser.add_argument("--approve-digest", help="Explicit authorization to send only the previewed summary")
    args = parser.parse_args()
    try:
        start, end = parse_time(args.start), parse_time(args.end)
        if args.device not in allowed_devices() or not 0 < end - start <= MAX_MINUTES * 60:
            raise ValueError("device not allowlisted or invalid time range")
        with SessionLocal() as db:
            events = query_events(db, args.device, start, end)
        summary = verified_summary(events, args.verified_firmware)
        digest = digest_window(args.device, start, end, events)
        if not args.approve_digest:
            print(json.dumps({"digest": digest, "official_input": summary, "network_call": False}))
            return
        if args.approve_digest != digest or not settings.session_review_evidence_dir:
            raise ValueError("window changed or private evidence directory not configured")
        directory = Path(settings.session_review_evidence_dir)
        if not directory.is_dir():
            raise ValueError("private evidence directory must already exist")
        destination = directory / f"{digest}.json"
        if destination.exists():
            raise ValueError("this window already has evidence")
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not key:
            raise ValueError("inject DEEPSEEK_API_KEY into this process")
        advice = choose_advice(summary, ACTIONS, key=key, model=os.environ.get("DEEPSEEK_MODEL", "deepseek-flash"))
        report = {"digest": digest, "source": "operator_verified_device", "summary": summary, "advice": advice}
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as handle:
            json.dump(report, handle, ensure_ascii=False)
        try:
            os.replace(handle.name, destination)
        finally:
            Path(handle.name).unlink(missing_ok=True)
        print(json.dumps({"digest": digest, "status": advice["status"]}))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Window evidence refused: {error}\n")


if __name__ == "__main__":
    main()
