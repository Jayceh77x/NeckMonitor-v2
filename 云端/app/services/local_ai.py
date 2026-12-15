"""Local-only AI evidence and scheduler. The operational database is read-only."""
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from math import ceil
from pathlib import Path

from app.services.deepseek_advice import choose_advice
from app.services.stats import CST, BAD_CLASSES, day_bounds

ACTIONS = {
    "check_wear": "先确认装置佩戴稳定，再解释角度和计时。",
    "check_screen": "把常用屏幕调到接近平视的位置。",
    "vary_posture": "工作间隙换个姿势，短暂起身活动。",
}
GAP_S = 120
PENDING_S = 120
WINDOW_S = 86400
WORN = (0, 1, 2)


def parts(rows):
    """Split a device timeline by explicit removal, new session or long gap."""
    segment = []
    for row in rows:
        if row["trigger_type"] == 3:
            continue
        if segment and (segment[-1]["posture_class"] == 3 or
                        row["session_id"] != segment[-1]["session_id"] or
                        row["ts"] - segment[-1]["ts"] > GAP_S):
            yield segment
            segment = []
        if row["session_id"] and row["posture_class"] in (*WORN, 3):
            if segment or row["posture_class"] in WORN:
                segment.append(row)
    if segment:
        yield segment


def summary(rows, start, end):
    worn = [r for r in rows if start <= r["ts"] < end and
            r["trigger_type"] != 3 and r["session_id"] and r["posture_class"] in WORN]
    spans = (
        (a["ts"], b["ts"])
        for segment in parts(rows) for a, b in zip(segment, segment[1:])
        if a["posture_class"] in WORN and b["posture_class"] in WORN
    )
    wear_s = sum(max(0, min(b, end) - max(a, start)) for a, b in spans)
    return {
        "wear_s": wear_s,
        "bad_s": sum(max(0, min(r["bad_duration_s"], 60)) for r in worn if r["posture_class"] in BAD_CLASSES),
        "event_count": len(worn),
        "peak_pitch_deg": round(max(abs(r["pitch"]) for r in worn) / 100, 2) if worn else None,
    }


def candidates(rows, now):
    last_anomaly = None
    segments = list(parts(rows))
    for index, segment in enumerate(segments):
        first, last = segment[0], segment[-1]
        start = first["ts"]
        if last["posture_class"] == 3:
            end = last["ts"] + 1
            reworn = index + 1 < len(segments) and segments[index + 1][0]["ts"] - last["ts"] < 120
            if not reworn and now - last["ts"] >= 120 and summary(segment, start, end)["wear_s"] >= 300:
                yield "session", start, end, "completed"
        elif now - last["ts"] <= GAP_S:
            for before, after in zip(segment, segment[1:]):
                boundary = (before["ts"] - start) // 1800
                if (after["ts"] - start) // 1800 > boundary:
                    yield "session", start, after["ts"] + 1, f"wear-{boundary + 1}"
        elif summary(segment, start, last["ts"] + 1)["wear_s"] >= 300:
            # A long gap closes the preceding segment even without an explicit class 3.
            yield "session", start, last["ts"] + 1, "completed"

        previous_bad = False
        for row in segment:
            bad = row["posture_class"] in BAD_CLASSES and row["bad_duration_s"] > 0
            if bad and not previous_bad:
                if last_anomaly is not None and row["ts"] - last_anomaly < 3600 and now - row["ts"] < 3600:
                    yield "anomaly", max(start, row["ts"] - 120), row["ts"] + 1, str(row["ts"])
                last_anomaly = row["ts"]
            previous_bad = bad


class LocalAI:
    def __init__(self, source, store, mode, devices, verified_firmware="", model=choose_advice, *, automatic_model=False,
                 automatic_after_ts=0):
        self.source = Path(source).resolve(strict=True)
        self.store = Path(store).resolve()
        if self.source == self.store:
            raise ValueError("AI results require a separate SQLite file")
        self.mode = mode
        self.devices = devices
        self.verified_firmware = sorted(firmware.strip() for firmware in verified_firmware.split(",") if firmware.strip())
        self.model = model
        self.automatic_model = automatic_model
        self.automatic_after_ts = automatic_after_ts
        with closing(self.connect_store()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, device TEXT NOT NULL, created INTEGER NOT NULL,
                automatic INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL, auto_id TEXT UNIQUE,
                input_id TEXT
            )""")
            if "input_id" not in {column[1] for column in db.execute("PRAGMA table_info(runs)")}:
                db.execute("ALTER TABLE runs ADD COLUMN input_id TEXT")
                db.execute("UPDATE runs SET input_id=id")
            db.execute("CREATE INDEX IF NOT EXISTS runs_device_created ON runs(device, created)")
            db.execute("CREATE INDEX IF NOT EXISTS runs_input ON runs(input_id)")

    def connect_store(self, *, readonly=False):
        if readonly:
            return sqlite3.connect(self.store.as_uri() + "?mode=ro", uri=True)
        return sqlite3.connect(self.store)

    def rows(self, device, start, end):
        with closing(sqlite3.connect(self.source.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(
                """SELECT ts, posture_class, trigger_type, session_id, bad_duration_s, pitch, fw_ver, battery
                FROM posture_event WHERE device_id=? AND ts>=? AND ts<? ORDER BY ts""",
                (device, start, end),
            ).fetchall()

    def latest(self, device):
        with closing(sqlite3.connect(self.source.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(
                """SELECT ts, posture_class, fw_ver, battery FROM posture_event
                WHERE device_id=? ORDER BY ts DESC LIMIT 1""",
                (device,),
            ).fetchone()

    def reports(self, device, now):
        with closing(self.connect_store(readonly=True)) as db:
            return [self.visible(payload, created, now) for payload, created in db.execute(
                "SELECT payload, created FROM runs WHERE device=? ORDER BY created DESC, rowid DESC LIMIT 50", (device,)
            )]

    @staticmethod
    def visible(payload, created, now):
        report = json.loads(payload)
        if report["status"] == "pending" and now - created >= PENDING_S:
            report.update(status="fallback", model_status="interrupted")
        return report

    def analyze(self, device, kind, start, end, now, *, trigger=None, rows=None):
        if rows is None:
            rows = self.rows(device, start - GAP_S, end + GAP_S)
        window_rows = [r for r in rows if start <= r["ts"] < end]
        metrics = summary(rows, start, end)
        result = {
            "kind": kind, "start_ts": start, "end_ts": end,
            "source": "automatic" if trigger else "manual",
            "summary": metrics,
            "review": {
                "classification": ("insufficient_data" if not metrics["event_count"] else
                                   "reported_bad_posture" if metrics["bad_s"] else "no_bad_increment"),
                "evidence": "离散佩戴上报。监测秒数只累计相邻同会话有效佩戴点之间、不超过120秒的区间。",
                "anomaly_ts": None,
            },
            "advice": ACTIONS["vary_posture"] if metrics["wear_s"] else ACTIONS["check_wear"],
            "status": "pending", "model_status": "pending",
        }
        if kind == "anomaly":
            result["review"]["anomaly_ts"] = int(trigger) if trigger is not None else next(
                (row["ts"] for row in window_rows if row["trigger_type"] != 3 and
                 row["posture_class"] in BAD_CLASSES and row["bad_duration_s"] > 0), None,
            )
        mode = "off" if self.mode == "deepseek" and trigger and not self.automatic_model else self.mode
        firmware = self.verified_firmware
        verified = bool(
            firmware and window_rows and all(r["fw_ver"] in firmware and not any(
                tag in r["fw_ver"].lower() for tag in ("bench", "mock", "demo", "sim", "test", "fixture", "synthetic")
            ) for r in window_rows)
        )
        will_call = bool(mode == "deepseek" and verified and metrics["event_count"]
                         and os.environ.get("LOCAL_AI_DEEPSEEK_KEY"))
        inputs = [1, device, kind, start, end, mode, self.verified_firmware,
                  os.environ.get("LOCAL_AI_DEEPSEEK_MODEL") if mode == "deepseek" else None,
                  verified, will_call, metrics]
        input_id = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        evidence = [[
            row["ts"], row["posture_class"], row["trigger_type"], row["session_id"],
            row["bad_duration_s"], row["pitch"], row["fw_ver"],
        ] for row in window_rows]
        identity = json.dumps([3, input_id, trigger, evidence], sort_keys=True)
        report_id = hashlib.sha256(identity.encode()).hexdigest()
        auto_id = report_id if trigger else None
        result["id"] = report_id
        result["model_requested"] = will_call
        with closing(self.connect_store()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT payload, created FROM runs WHERE id=?", (report_id,)
            ).fetchone()
            if existing:
                return self.visible(*existing, now)
            cached = db.execute("SELECT payload, created FROM runs WHERE input_id=? ORDER BY rowid LIMIT 1",
                                (input_id,)).fetchone()
            if cached:
                cached_result = self.visible(*cached, now)
                result.update({key: cached_result[key] for key in ("status", "model_status", "advice")})
                result["model_requested"] = False
            day_start, _ = day_bounds(datetime.fromtimestamp(now, CST).date())
            if trigger:
                day_count, anomalies = db.execute(
                    """SELECT COALESCE(SUM(created>=?),0), COALESCE(SUM(kind='anomaly' AND created>?),0)
                    FROM runs WHERE device=? AND automatic=1 AND created>=?""",
                    (day_start, now - 3600, device, min(day_start, now - 3600)),
                ).fetchone()
                if day_count >= 30 or (kind == "anomaly" and anomalies >= 2):
                    return dict(result, status="limited", model_status="quota", model_requested=False)
            if will_call and not cached:
                count = db.execute(
                    """SELECT COUNT(*) FROM runs WHERE device=? AND created>=?
                    AND json_extract(payload, '$.model_requested')=1""", (device, day_start),
                ).fetchone()[0]
                if count >= 30:
                    result.update(status="fallback", model_status="model_quota", model_requested=False)
                    if trigger:
                        result["id"] = auto_id
                        db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)",
                                   (auto_id, device, now, True, kind, json.dumps(result), auto_id, None))
                    return result
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)",
                       (report_id, device, now, bool(trigger), kind, json.dumps(result), auto_id, input_id))
        if cached:
            return result

        status = "not_configured"
        if not metrics["event_count"]:
            result.update(status="insufficient_data", model_status="not_needed")
        elif mode == "simulate":
            result.update(status="simulated", model_status="simulated")
        elif mode == "deepseek":
            if will_call:
                try:
                    advice = self.model(
                        {"kind": kind, **metrics}, ACTIONS,
                        key=os.environ.get("LOCAL_AI_DEEPSEEK_KEY", ""),
                        model=os.environ.get("LOCAL_AI_DEEPSEEK_MODEL", "deepseek-flash"),
                    )
                    status = advice["status"]
                    if status == "deepseek":
                        result.update(status=status, model_status=status, advice=advice["text"])
                except (OSError, ValueError, TypeError, KeyError):
                    status = "request_failed"
            elif not verified:
                status = "unverified_firmware"
        if result["status"] == "pending":
            result.update(status="fallback", model_status=status)
        with closing(self.connect_store()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for row_id, payload in db.execute("SELECT id, payload FROM runs WHERE input_id=?", (input_id,)).fetchall():
                stored = json.loads(payload)
                stored.update({key: result[key] for key in ("status", "model_status", "advice")})
                db.execute("UPDATE runs SET payload=? WHERE id=?", (json.dumps(stored), row_id))
        return result

    def tick(self, now):
        local = datetime.fromtimestamp(now, CST)
        day_start, _ = day_bounds(local.date())
        for device in sorted(self.devices):
            rows = self.rows(device, min(day_start, now - WINDOW_S), now + 1)
            if local.hour >= 22 and day_start + 22 * 3600 >= self.automatic_after_ts:
                self.analyze(device, "daily", day_start, day_start + 22 * 3600, now, trigger="22h", rows=rows)
            for kind, start, end, trigger in candidates(rows, now):
                if end - 1 >= self.automatic_after_ts and ((kind == "session" and now - end < 600) or kind == "anomaly"):
                    self.analyze(device, kind, start, end, now, trigger=trigger, rows=rows)

    def baseline(self, device, today, intervention):
        week = [today - timedelta(days=index) for index in range(7, 0, -1)]
        dates = set(week)
        windows = []
        if intervention and today - timedelta(days=90) <= intervention < today:
            windows = [
                [intervention + timedelta(days=offset) for offset in offsets
                 if intervention + timedelta(days=offset) < today]
                for offsets in (range(-7, 0), range(1, 8))
            ]
            dates.update(day for days in windows for day in days)
        per_day = {}
        angles = {}
        for day in sorted(dates):
            start, end = day_bounds(day)
            rows = self.rows(device, start - GAP_S, end + GAP_S)
            metrics = summary(rows, start, end)
            if metrics["wear_s"] >= 300 and metrics["event_count"] >= 3:
                per_day[day] = metrics
                pitch = [r["pitch"] / 100 for r in rows if start <= r["ts"] < end
                         and r["trigger_type"] != 3 and r["session_id"] and r["posture_class"] == 0]
                if len(pitch) >= 3:
                    angles[day] = sum(pitch) / len(pitch)

        eligible = sorted(angles[day] for day in week if day in angles)
        baseline = {"status": "insufficient_data", "days": len(eligible), "pitch_p80_deg": None, "mean_bad_s": None}
        if len(eligible) >= 3:
            values = [per_day[day]["bad_s"] for day in week if day in angles]
            baseline.update(status="ready", pitch_p80_deg=round(eligible[ceil(0.8 * len(eligible)) - 1], 2),
                            mean_bad_s=round(sum(values) / len(values), 1),
                            suggestion="以候选平视俯仰参考值复核佩戴稳定性，并继续记录同类活动。")
        trend = {"status": "insufficient_data" if intervention else "not_requested",
                 "before": None, "after": None, "delta_bad_ratio": None}
        for key, days in zip(("before", "after"), windows):
            eligible_days = [per_day[day] for day in days if day in per_day]
            if eligible_days:
                wear = sum(day["wear_s"] for day in eligible_days)
                bad = sum(day["bad_s"] for day in eligible_days)
                trend[key] = {"days": len(eligible_days), "wear_s": wear, "bad_s": bad, "bad_ratio": round(bad / wear, 4)}
        if all(trend[key] and trend[key]["days"] >= 3 for key in ("before", "after")):
            trend.update(status="ready", delta_bad_ratio=round(trend["after"]["bad_ratio"] - trend["before"]["bad_ratio"], 4))
        return {"baseline": baseline, "trend": trend}
