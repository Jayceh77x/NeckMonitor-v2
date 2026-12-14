import os
import sys
import tempfile
from datetime import timedelta

sys.stdout.reconfigure(encoding="utf-8")

from test_env import install_loopback_fallback, setup_real_stack

install_loopback_fallback()
REAL_STACK = setup_real_stack()

if not REAL_STACK:
    _smoke_db = os.path.join(tempfile.gettempdir(), "neck_smoke.db")
    if os.path.exists(_smoke_db):
        os.remove(_smoke_db)
    os.environ["DATABASE_URL"] = "sqlite:///" + _smoke_db.replace(chr(92), "/")
    os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"
print("数据栈：", "真 MySQL/Redis（*_test 库 + Redis db1）" if REAL_STACK else "sqlite + 死端口 Redis（降级路径）")

from fastapi.testclient import TestClient

from app.main import app
from app.services.stats import day_bounds, today_cst

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


with TestClient(app) as client:
    r = client.get("/")
    check("健康检查", r.status_code == 200 and r.json()["code"] == 0, r.text[:80])

    r = client.get("/docs")
    check("Swagger 文档", r.status_code == 200)

    r = client.get("/api/v1/report/daily?device_id=NOEXIST")
    d = r.json()
    check("空库日报不 500", r.status_code == 200 and d["code"] == 0 and len(d["data"]["hourly"]) == 24)

    r = client.get("/api/v1/report/trend?device_id=NOEXIST&days=3")
    check("空库趋势不 500", r.status_code == 200 and r.json()["code"] == 0 and len(r.json()["data"]["points"]) == 3)

    r = client.get("/api/v1/device/NOEXIST/status")
    check("空库设备状态不 500", r.status_code == 200 and r.json()["code"] == 0)

    r = client.get("/api/v1/group/overview")
    check("空库群体视图不 500", r.status_code == 200 and r.json()["code"] == 0)

    # Several fixtures add offsets and are queried as today's report.
    ts = day_bounds(today_cst())[0] + 12 * 3600
    push_body = {
        "resource": "device.property",
        "event": "report",
        "event_time": "20261105T080000Z",
        "event_time_ms": 1793865600123,
        "request_id": "req-1",
        "notify_data": {
            "header": {
                "device_id": "DEV001",
                "product_id": "POSTURE_BAND",
                "gateway_id": "DEV001",
                "tags": {"region": "cn-north"},
            },
            "body": {
                "services": [
                    {
                        "service_id": "posture",
                        "event_time": "20261105T080000Z",
                        "properties": {
                            "ts": ts,
                            "session_id": "a1b2c3d4e5f6",
                            "posture_class": 2,
                            "bad_duration_s": 15,
                            "pitch": 2850,
                            "roll": 120,
                            "motion_var": 340,
                            "battery": 88,
                            "fw_ver": "1.0.3",
                            "trigger": 2,
                            "ts_valid": 1,
                        },
                    }
                ]
            },
        },
    }
    r = client.post("/api/v1/iotda/push", json=push_body)
    check("IoTDA 推送(含冗余字段)", r.status_code == 200 and r.json() == {"result_code": 0}, r.text[:60])

    r = client.post("/api/v1/iotda/push", json=push_body)
    check("IoTDA 重复推送仍 200", r.status_code == 200 and r.json() == {"result_code": 0})

    r = client.post("/api/v1/iotda/push", content=b"not-a-json", headers={"Content-Type": "application/json"})
    check("IoTDA 非法报文仍 200", r.status_code == 200 and r.json() == {"result_code": 0})

    r = client.get("/api/v1/report/daily?device_id=DEV001")
    d = r.json()["data"]
    check("推送后日报按真实时长口径", d["total_s"] == 60 and d["bad_s"] in (15, 30) and d["bad_ratio"] in (0.25, 0.5),
          f"total_s={d['total_s']} bad_s={d['bad_s']} ratio={d['bad_ratio']}（Redis 降级时重复推送不去重，bad_s 翻倍属预期）")

    r = client.post("/api/v1/events", json={
        "device_id": "DEV002",
        "session_id": "f6e5d4c3b2a1",
        "ts": ts + 60,
        "posture_class": 1,
        "bad_duration_s": 10,
        "pitch": 1500,
        "roll": 80,
        "motion_var": 120,
        "battery": 92,
        "fw_ver": "1.0.3",
        "trigger": 2,
    })
    check("手动补录事件", r.status_code == 200 and r.json()["code"] == 0 and r.json()["data"]["event_id"] > 0, r.text[:80])

    r = client.get("/api/v1/advice?device_id=DEV001")
    d = r.json()["data"]
    check("获取建议", r.json()["code"] == 0 and d["id"] > 0 and len(d["advice_text"]) > 0, d["advice_text"][:40])

    advice_id = d["id"]
    r = client.post(f"/api/v1/advice/{advice_id}/feedback", json={
        "feedback_helpful": 1,
        "feedback_note": "提醒很及时",
    })
    check("建议反馈", r.json()["code"] == 0, r.text[:60])

    r = client.post("/api/v1/advice/999999/feedback", json={"feedback_helpful": 1})
    check("反馈不存在建议返回业务错误", r.json()["code"] == 4004, r.text[:60])

    r = client.post("/api/v1/events", json={"device_id": "X"})
    check("参数校验错误返回中文", r.json()["code"] == 1001 and "参数" in r.json()["msg"], r.text[:80])

    r = client.get("/api/v1/group/overview")
    d = r.json()["data"]
    check("群体视图有排行", len(d["items"]) >= 2 and d["items"][0]["rank"] == 1,
          f"设备数={len(d['items'])} 第一名={d['items'][0]['device_id']}")

    r = client.get("/api/v1/device/DEV001/status")
    d = r.json()["data"]
    check("设备状态含库内信息", d["latest_posture_class"] == 2 and d["battery"] == 88 and d["latest_ts"] == ts,
          f"class={d['latest_posture_class']} battery={d['battery']}")

    r = client.post("/api/v1/events", json={
        "device_id": "DEV003",
        "ts": ts + 120,
        "battery": 66,
        "fw_ver": "1.0.3",
        "trigger": 3,
    })
    check("trigger=3 基线报文可省 session/class", r.status_code == 200 and r.json()["code"] == 0 and r.json()["data"]["event_id"] > 0, r.text[:80])

    r = client.get("/api/v1/device/DEV003/status")
    d = r.json()["data"]
    check("基线报文电量可见", d["battery"] == 66 and d["latest_posture_class"] is None, f"battery={d['battery']}")

    r = client.get("/api/v1/report/daily?device_id=DEV003")
    d = r.json()["data"]
    check("基线报文不计入时长", d["total_s"] == 0 and d["session_cnt"] == 0 and d["risk_level"] == 0,
          f"total_s={d['total_s']} session_cnt={d['session_cnt']}")

    for i in range(4):
        r = client.post("/api/v1/events", json={
            "device_id": "DEV004",
            "session_id": "0123456789ab",
            "ts": ts + 200 + i * 60,
            "posture_class": 0,
            "bad_duration_s": 0,
            "pitch": 1000,
            "roll": 50,
            "motion_var": 80,
            "battery": 90,
            "fw_ver": "1.0.3",
            "trigger": 2,
        })
    for i in range(4):
        r = client.post("/api/v1/events", json={
            "device_id": "DEV004",
            "session_id": "0123456789ab",
            "ts": ts + 460 + i * 60,
            "posture_class": 3,
            "bad_duration_s": 0,
            "pitch": 0,
            "roll": 0,
            "motion_var": 0,
            "battery": 90,
            "fw_ver": "1.0.3",
            "trigger": 2,
        })
    r = client.get("/api/v1/report/daily?device_id=DEV004")
    d = r.json()["data"]
    check("首次摘下结束会话，后续 class 3 不再延长", d["bad_s"] == 0 and d["bad_ratio"] == 0.0 and d["total_s"] == 260,
          f"bad_s={d['bad_s']} total_s={d['total_s']}")

    r = client.post("/api/v1/events", json={
        "device_id": "DEV005",
        "session_id": "fedcba987654",
        "ts": ts + 700,
        "posture_class": 2,
        "bad_duration_s": 95,
        "pitch": 2800,
        "roll": 100,
        "motion_var": 300,
        "battery": 85,
        "fw_ver": "1.0.3",
        "trigger": 2,
    })
    r = client.get("/api/v1/report/daily?device_id=DEV005")
    d = r.json()["data"]
    check("bad_duration_s 超 60 截断为 60", d["bad_s"] == 60 and d["total_s"] == 60,
          f"bad_s={d['bad_s']} total_s={d['total_s']}")

    for i in range(2):
        client.post("/api/v1/events", json={
            "device_id": "DEV006",
            "session_id": "aaaabbbbcccc",
            "ts": ts + 800 + i * 60,
            "posture_class": 3,
            "bad_duration_s": 0,
            "battery": 90,
            "trigger": 2,
        })
    r = client.get("/api/v1/report/daily?device_id=DEV006")
    d = r.json()["data"]
    check("纯 class3 会话不计时长与会话数", d["total_s"] == 0 and d["session_cnt"] == 0 and d["bad_s"] == 0,
          f"total_s={d['total_s']} session_cnt={d['session_cnt']}")

    r = client.post("/api/v1/events", json={
        "device_id": "DEV007", "session_id": "ddddddddddd1", "ts": ts + 900,
        "posture_class": 1, "battery": 200, "trigger": 2,
    })
    check("battery=200 越界返回 422/1001", r.status_code == 422 and r.json()["code"] == 1001, r.text[:60])

    r = client.post("/api/v1/events", json={
        "device_id": "DEV007", "session_id": "ddddddddddd1", "ts": ts + 900,
        "posture_class": 1, "pitch": 20000, "trigger": 2,
    })
    check("pitch=20000 越界返回 422/1001", r.status_code == 422 and r.json()["code"] == 1001, r.text[:60])

    r = client.get("/api/v1/group/overview?date=not-a-date")
    check("群体视图非法日期返回 422/1001", r.status_code == 422 and r.json()["code"] == 1001, r.text[:60])

    bad_push = {"notify_data": {"header": {"device_id": "DEV008"}, "body": {"services": [
        {"service_id": "posture", "properties": {
            "ts": ts + 950, "session_id": "eeeeeeeeeee1", "posture_class": 1,
            "battery": 200, "trigger": 2,
        }}
    ]}}}
    r = client.post("/api/v1/iotda/push", json=bad_push)
    check("IoTDA 属性越界仍 200 且跳过", r.status_code == 200 and r.json() == {"result_code": 0})

    from app.config import settings as _settings
    from app.db import SessionLocal as _SessionLocal
    from app.models import PostureEvent as _PostureEvent
    from app.services.ingest import _spool_append, _spool_path, drain_spool

    _settings.event_spool_path = os.path.join(tempfile.gettempdir(), "neck_smoke_spool.jsonl")
    if os.path.exists(_settings.event_spool_path):
        os.remove(_settings.event_spool_path)
    _spool_append({
        "device_id": "SPOOL001", "product_id": None, "ts": ts + 1000,
        "session_id": "ffffffffff01", "posture_class": 1, "bad_duration_s": 20,
        "pitch": 1200, "roll": 0, "motion_var": 50, "battery": 80,
        "fw_ver": "1.0.3", "trigger": 2, "ts_valid": 1,
    })
    check("本地兜底文件可写入", _spool_path().exists())
    replayed = drain_spool()
    with _SessionLocal() as _db:
        row = _db.query(_PostureEvent).filter_by(device_id="SPOOL001").one_or_none()
    check("本地兜底重放后入库且文件清除",
          replayed == 1 and row is not None and row.bad_duration_s == 20 and not _spool_path().exists(),
          f"replayed={replayed}")

    baseline_today = today_cst()
    baseline_cases = (
        ("BASELINE-COLD", [(1, 1000, 0), (3, 1600, 10)], 20, 0.0, False),
        ("BASELINE-HIGH", [(1, 1000, 0), (3, 1600, 10), (14, 2200, 20)], 20, 100.0, True),
        ("BASELINE-LOW", [(1, 1000, 0), (3, 1600, 10), (14, 2200, 20)], 5, -50.0, False),
    )
    for device_id, history, current_bad_s, deviation, should_remind in baseline_cases:
        advice_path = f"/api/v1/advice?device_id={device_id}"
        empty_advice = client.get(advice_path).json()["data"]
        current_pitch = 2600 if current_bad_s == 20 else 2000
        events = history + [(15, 5500, 60), (0, current_pitch, current_bad_s)]
        for days_ago, pitch, bad_s in events:
            day_start, _ = day_bounds(baseline_today - timedelta(days=days_ago))
            response = client.post("/api/v1/events", json={
                "device_id": device_id, "ts": day_start + 60, "session_id": "a1b2c3d4e5f6",
                "posture_class": 1 if bad_s else 0, "pitch": pitch, "bad_duration_s": bad_s,
            })
            assert response.json()["code"] == 0, response.text
        result = client.get(advice_path).json()["data"]
        check(
            f"个人基线 {device_id}",
            result["advice_id"] == empty_advice["advice_id"]
            and result["content"] != empty_advice["content"]
            and result["evidence"]["baseline_deviation_pct"] == deviation
            and ("高于个人近期参考线 22.0°" in result["content"]) == should_remind,
            f"偏离 {result['evidence']['baseline_deviation_pct']}%",
        )

    r = client.get("/openapi.json")
    has_summary = all(
        m.get("summary")
        for p in r.json()["paths"].values()
        for m in p.values()
        if isinstance(m, dict)
    )
    check("所有接口都有中文 summary", has_summary, f"接口数={len(r.json()['paths'])}")

print()
print(f"共 {len(PASSED) + len(FAILED)} 项：通过 {len(PASSED)}，失败 {len(FAILED)}")
if FAILED:
    print("失败项：", FAILED)
    sys.exit(1)
