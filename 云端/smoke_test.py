import os
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")

from test_env import install_loopback_fallback

install_loopback_fallback()

_smoke_db = os.path.join(tempfile.gettempdir(), "neck_smoke.db")
if os.path.exists(_smoke_db):
    os.remove(_smoke_db)
os.environ["DATABASE_URL"] = "sqlite:///" + _smoke_db.replace(chr(92), "/")
os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"

import time

from fastapi.testclient import TestClient

from app.main import app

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

    ts = int(time.time())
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
    check("推送后日报有数据", d["total_s"] in (30, 60) and d["bad_s"] in (30, 60) and d["bad_ratio"] == 1.0,
          f"total_s={d['total_s']} bad_s={d['bad_s']}")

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