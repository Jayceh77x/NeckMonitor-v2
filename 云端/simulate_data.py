"""14 天模拟数据生成器（W2 AI 基线层验收用，执行方案 §11.2 A）。

生成 14 天「每 60 s 一条」的稀疏事件流（契约 §1.5 口径）：
- 每日 03:00 一条 trigger=3 基线报文（不带 session/class）
- 每日 3 个佩戴会话：class 0/1/2/3 全覆盖、trigger=1/2、正常段静默、bad 段每 60 s 一条
- 不良占比随天数线性改善（35% → ~13%），使 trend=improving、effect_pct 为正
- 第 7 天签发一条建议（created_at=7 天前），下次 GET /advice 触发 effect_pct 回填

写入 .env 指定的正式库（device_id=sim-001，与真机 neck-001 隔离）。
运行：cd 云端 && python simulate_data.py
"""
import random
import sys
import time
from datetime import date, datetime, time as dtime, timedelta, timezone

sys.stdout.reconfigure(encoding="utf-8")

from test_env import install_loopback_fallback

install_loopback_fallback()

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.cache import get_redis
from app.db import SessionLocal
from app.main import app
from app.models import Advice, DailyStat, Device, PostureEvent


CST = timezone(timedelta(hours=8))
DEVICE_ID = "sim-001"
DAYS = 14
random.seed(20261108)

SESSIONS_PER_DAY = (
    (dtime(9, 0), 2 * 3600 + 1800),
    (dtime(14, 0), 3 * 3600 + 1800),
    (dtime(20, 0), 2 * 3600),
)


def bad_ratio_of(days_ago: int) -> float:
    return max(0.10, 0.35 - (DAYS - days_ago) * 0.017)


def ts_at(d: date, h: dtime, offset_s: int = 0) -> int:
    return int(datetime.combine(d, h, tzinfo=CST).timestamp()) + offset_s


def build_events():
    today = datetime.now(CST).date()
    now_ts = int(datetime.now(CST).timestamp())
    events = []
    for days_ago in range(DAYS, -1, -1):
        d = today - timedelta(days=days_ago)
        base_ts = ts_at(d, dtime(3, 0))
        if base_ts < now_ts:
            events.append({
                "ts": base_ts,
                "battery": 60 + DAYS - days_ago,
                "fw_ver": "1.0.3",
                "trigger": 3,
            })
        ratio = bad_ratio_of(days_ago)
        for si, (start, length_s) in enumerate(SESSIONS_PER_DAY):
            sid = f"{days_ago:04x}{si:02x}a1b2c3"
            t0 = ts_at(d, start)
            if t0 >= now_ts:
                continue
            length_s = min(length_s, now_ts - t0)
            bad_total = int(length_s * ratio)
            seg_count = 3
            seg_bad = bad_total // seg_count
            t = t0
            events.append(_evt(sid, t, 0, 0, trigger=2))
            for k in range(seg_count):
                t += length_s // seg_count - seg_bad
                cls = 1 if k % 2 == 0 else 2
                for j in range(seg_bad // 60):
                    events.append(_evt(sid, t + j * 60, cls, 60, trigger=1))
                t += seg_bad
            events.append(_evt(sid, t, 3, 0, trigger=2))
    return events


def _evt(session_id: str, ts: int, cls: int, bad: int, trigger: int) -> dict:
    pitch = {0: 800, 1: 2200, 2: 3400, 3: 0}[cls] + random.randint(-200, 200)
    return {
        "session_id": session_id,
        "ts": ts,
        "posture_class": cls,
        "bad_duration_s": bad,
        "pitch": pitch,
        "roll": random.randint(-300, 300),
        "motion_var": random.randint(50, 400),
        "battery": 85,
        "fw_ver": "1.0.3",
        "trigger": trigger,
    }


def reset_sim_data():
    with SessionLocal() as db:
        db.execute(delete(PostureEvent).where(PostureEvent.device_id == DEVICE_ID))
        db.execute(delete(Advice).where(Advice.device_id == DEVICE_ID))
        db.execute(delete(DailyStat).where(DailyStat.device_id == DEVICE_ID))
        db.execute(delete(Device).where(Device.device_id == DEVICE_ID))
        db.commit()
    r = get_redis()
    r.delete_pattern(f"dedup:evt:{DEVICE_ID}:*")
    r.delete_pattern(f"cache:report:daily:{DEVICE_ID}:*")
    r.delete(f"sess:cur:{DEVICE_ID}")
    r.delete(f"dev:online:{DEVICE_ID}")


def seed_old_advice():
    issued = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=7)
    with SessionLocal() as db:
        db.add(Advice(
            device_id=DEVICE_ID,
            advice_text="你下午低头最集中，建议该时段每小时起身活动 2 分钟。",
            level=2,
            effect_pct=None,
            created_at=issued,
        ))
        db.commit()


def main():
    reset_sim_data()
    events = build_events()
    t0 = time.time()
    with TestClient(app) as client:
        sent = 0
        deduped = 0
        for evt in events:
            body = {"device_id": DEVICE_ID, **evt}
            r = client.post("/api/v1/events", json=body)
            data = r.json().get("data") or {}
            if r.status_code == 200 and r.json().get("code") == 0:
                if data.get("deduped"):
                    deduped += 1
                else:
                    sent += 1
        elapsed = time.time() - t0
        print(f"落库 {sent}/{len(events)} 条（被去重 {deduped} 条），耗时 {elapsed:.1f}s（吞吐 {sent / elapsed:.0f} 条/s）")

        seed_old_advice()
        client.get(f"/api/v1/advice?device_id={DEVICE_ID}")

        r = client.get(f"/api/v1/report/trend?device_id={DEVICE_ID}&days={DAYS}")
        trend = r.json()["data"]
        print(f"trend = {trend['trend']}  baseline mean={trend['baseline']['bad_total_s_mean']} std={trend['baseline']['bad_total_s_std']}")

        r = client.get(f"/api/v1/report/daily?device_id={DEVICE_ID}")
        daily = r.json()["data"]
        print(f"今日佩戴 {daily['total_s'] // 60} 分钟，不良 {daily['bad_total_s'] // 60} 分钟，risk_level={daily['risk_level']}")

    with SessionLocal() as db:
        rows = db.execute(
            select(Advice).where(Advice.device_id == DEVICE_ID).order_by(Advice.created_at)
        ).scalars().all()
        for adv in rows:
            print(f"advice#{adv.id} issued={adv.created_at} effect_pct={adv.effect_pct}")


if __name__ == "__main__":
    main()