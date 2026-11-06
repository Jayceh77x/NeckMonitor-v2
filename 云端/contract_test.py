"""契约一致性测试：从接口契约 §3.2–3.6 抽取 JSON 样例，逐字段断言后端响应。

数据来源：`文档/华为ICT创新赛_接口契约.md`（v1.3）。
样例抽不出来时使用文件末尾 FALLBACK，并注明契约行号。
运行：cd 云端 && python contract_test.py
"""
import json
import os
import re
import sys
import tempfile
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

from test_env import install_loopback_fallback

install_loopback_fallback()

_db = os.path.join(tempfile.gettempdir(), "neck_contract.db")
if os.path.exists(_db):
    os.remove(_db)
os.environ["DATABASE_URL"] = "sqlite:///" + _db.replace("\\", "/")
os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"

from fastapi.testclient import TestClient

from app.main import app
from app.services.stats import risk_level_of

CONTRACT_PATH = Path(__file__).resolve().parents[1] / "文档" / "华为ICT创新赛_接口契约.md"
CST = timezone(timedelta(hours=8))
DEVICE_ID = "CONTRACT-DEV"

PASSED = []
FAILED = []

FALLBACK = {
    "3.2": (
        {
            "date": "",
            "bad_total_s": 0,
            "session_cnt": 0,
            "worst_hour": 0,
            "risk_level": 0,
            "hourly": [{"hour": 0, "bad_s": 0}],
        },
        "契约 §3.2（约 214–226 行）",
    ),
    "3.3": (
        {
            "days": 0,
            "series": [{"date": "", "bad_total_s": 0, "risk_level": 0}],
            "baseline": {"bad_total_s_mean": 0, "bad_total_s_std": 0},
            "trend": "",
        },
        "契约 §3.3（约 236–246 行）",
    ),
    "3.4": (
        {
            "advice_id": 0,
            "issued_at": "",
            "advice_type": "",
            "content": "",
            "evidence": {"worst_hour": 0, "baseline_deviation_pct": 0.0},
            "eval_window_days": 0,
            "effect_pct": None,
        },
        "契约 §3.4（约 254–267 行）",
    ),
    "3.5": ({"helpful": True, "note": ""}, "契约 §3.5（约 273–277 行）"),
    "3.6": (
        {
            "device_id": "",
            "online": True,
            "battery": 0,
            "fw_ver": "",
            "last_seen": "",
        },
        "契约 §3.6（约 284–292 行）",
    ),
}


def record(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(f"{'PASS' if cond else 'FAIL'}  {name}  {detail}")


def kind_name(value):
    if value is None:
        return "null/number"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def kind_ok(expected, actual):
    if expected is None:
        return actual is None or (isinstance(actual, (int, float)) and not isinstance(actual, bool))
    if isinstance(expected, bool):
        return isinstance(actual, bool)
    if isinstance(expected, (int, float)):
        return isinstance(actual, (int, float)) and not isinstance(actual, bool)
    if isinstance(expected, str):
        return isinstance(actual, str)
    if isinstance(expected, list):
        return isinstance(actual, list)
    if isinstance(expected, dict):
        return isinstance(actual, dict)
    return False


def check_object(label, expected, actual):
    if not isinstance(actual, dict):
        record(label, False, f"期望 object，实际 {kind_name(actual)}")
        return
    for key, exp in expected.items():
        path = f"{label}.{key}"
        if key not in actual:
            record(path, False, "缺字段")
            continue
        val = actual[key]
        if isinstance(exp, dict):
            check_object(path, exp, val)
        elif isinstance(exp, list):
            if not isinstance(val, list):
                record(path, False, f"期望 list，实际 {kind_name(val)}")
                continue
            record(path, True, f"list[{len(val)}]")
            if exp:
                for i, item in enumerate(val):
                    check_object(f"{path}[{i}]", exp[0], item)
        else:
            record(path, kind_ok(exp, val), f"期望 {kind_name(exp)}，实际 {kind_name(val)}")


def locate_section(text, num):
    marker = f"### {num} "
    start = text.find(marker)
    if start < 0:
        return None, None
    body_start = start + len(marker)
    candidates = []
    for end_marker in ("\n### 3.", "\n---"):
        pos = text.find(end_marker, body_start)
        if pos >= 0:
            candidates.append(pos)
    end = min(candidates) if candidates else len(text)
    return text[start:end], start


def extract_json(text, num):
    section, start = locate_section(text, num)
    if section is None:
        return None, None
    match = re.search(r"```json\s*\n(.*?)\n```", section, re.S)
    if match is None:
        return None, None
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None, None
    line_start = text[:start].count("\n") + 1
    line_end = line_start + section.count("\n")
    return payload, f"契约 {line_start}-{line_end} 行"


def extract_paths(text):
    paths = {}
    for line in text.splitlines():
        match = re.match(r"\|\s*(GET|POST)\s*\|\s*`(/[^`]+)`\s*\|", line)
        if match:
            paths[match.group(2).split("?")[0]] = match.group(2)
    return paths


text = CONTRACT_PATH.read_text(encoding="utf-8")
samples = {}
for num in ("3.2", "3.3", "3.4", "3.5", "3.6"):
    payload, source = extract_json(text, num)
    if payload is None:
        payload, source = FALLBACK[num]
        print(f"注意  契约 §{num} 样例抽取失败，使用硬编码期望（来源：{source}）")
    else:
        print(f"提取  契约 §{num} 样例（来源：{source}）")
    samples[num] = payload

paths = extract_paths(text)
daily_tpl = paths.get("/report/daily", "")
trend_tpl = paths.get("/report/trend", "")
advice_tpl = paths.get("/advice", "")
status_tpl = paths.get("/device/{device_id}/status", "")
print()

record("契约 §3.1 /report/daily 使用 device_id 查询", "device_id=" in daily_tpl and "user_id" not in daily_tpl, daily_tpl)
record("契约 §3.1 /report/trend 使用 device_id 查询", "device_id=" in trend_tpl and "user_id" not in trend_tpl, trend_tpl)
record("契约 §3.1 /advice 使用 device_id 查询", "device_id=" in advice_tpl and "user_id" not in advice_tpl, advice_tpl)

today = datetime.now(CST).date()
today_str = today.isoformat()



def api_path(template):
    path = template.replace("{id}", DEVICE_ID).replace("{device_id}", DEVICE_ID).replace("{YYYY-MM-DD}", today_str)
    if not path.startswith("/api/v1"):
        path = "/api/v1" + path
    return path


def ts_at(day_offset, hour, minute=0):
    day = today - timedelta(days=day_offset)
    return int(datetime.combine(day, time(hour, minute), tzinfo=CST).timestamp())


seed_events = [
    ("aaaaaaaaaaaa", ts_at(0, 9, 0), 2, 87),
    ("bbbbbbbbbbbb", ts_at(0, 14, 0), 1, 92),
    ("bbbbbbbbbbbb", ts_at(0, 14, 30), 3, 92),
    ("cccccccccccc", ts_at(1, 15, 0), 2, 85),
    ("dddddddddddd", ts_at(2, 10, 0), 1, 80),
]

with TestClient(app) as client:
    seed_ok = True
    for session_id, ts, posture_class, battery in seed_events:
        r = client.post("/api/v1/events", json={
            "device_id": DEVICE_ID,
            "session_id": session_id,
            "ts": ts,
            "posture_class": posture_class,
            "bad_duration_s": 15,
            "pitch": 1500,
            "roll": 80,
            "motion_var": 120,
            "battery": battery,
            "fw_ver": "0.1.0",
            "trigger": 2,
        })
        seed_ok = seed_ok and r.status_code == 200 and r.json().get("code") == 0
    record("准备契约测试数据（5 条事件 / 2 个会话 / 3 天）", seed_ok)

    daily_path = api_path(daily_tpl)
    r = client.get(daily_path)
    record("§3.2 GET /report/daily 返回 HTTP 200", r.status_code == 200, r.text[:80])
    daily = r.json().get("data") if r.status_code == 200 else None
    check_object("§3.2", samples["3.2"], daily)
    if isinstance(daily, dict):
        record("§3.2 session_cnt = 当日 distinct session_id 数", daily.get("session_cnt") == 2, f"实际 {daily.get('session_cnt')}")
        record("§3.2 worst_hour = bad_s 最大的小时", daily.get("worst_hour") == 14, f"实际 {daily.get('worst_hour')}")
        record("§3.2 risk_level 在 0–3", daily.get("risk_level") in (0, 1, 2, 3), f"实际 {daily.get('risk_level')}")

    trend_path = api_path(trend_tpl)
    r = client.get(trend_path)
    record("§3.3 GET /report/trend 返回 HTTP 200", r.status_code == 200, r.text[:80])
    trend = r.json().get("data") if r.status_code == 200 else None
    check_object("§3.3", samples["3.3"], trend)
    if isinstance(trend, dict):
        record("§3.3 trend 取值合法", trend.get("trend") in ("improving", "stable", "worsening"), f"实际 {trend.get('trend')}")

    advice_path = api_path(advice_tpl)
    r = client.get(advice_path)
    record("§3.4 GET /advice 返回 HTTP 200", r.status_code == 200, r.text[:80])
    advice = r.json().get("data") if r.status_code == 200 else None
    check_object("§3.4", samples["3.4"], advice)
    if isinstance(advice, dict):
        record("§3.4 advice_type 固定 posture_reminder", advice.get("advice_type") == "posture_reminder", f"实际 {advice.get('advice_type')}")
        record("§3.4 eval_window_days = 7", advice.get("eval_window_days") == 7, f"实际 {advice.get('eval_window_days')}")
        record("§3.4 effect_pct 暂为 null", advice.get("effect_pct") is None, f"实际 {advice.get('effect_pct')}")

    advice_id = advice.get("advice_id") if isinstance(advice, dict) else 0
    feedback_body = samples["3.5"]
    r = client.post(f"/api/v1/advice/{advice_id}/feedback", json=feedback_body)
    record("§3.5 契约请求体 {helpful, note} 被接受（非 422）", r.status_code == 200 and r.json().get("code") == 0, r.text[:80])

    r = client.get(advice_path)
    updated = r.json().get("data") if r.status_code == 200 else {}
    record("§3.5 契约字段落库为 feedback_helpful=1", updated.get("feedback_helpful") == 1, f"实际 {updated.get('feedback_helpful')}")
    record("§3.5 契约字段 note 落库", updated.get("feedback_note") == feedback_body.get("note"), f"实际 {updated.get('feedback_note')}")

    r = client.post(f"/api/v1/advice/{advice_id}/feedback", json={"feedback_helpful": 0, "feedback_note": "旧字段"})
    record("§3.5 旧字段 {feedback_helpful, feedback_note} 仍被接受", r.status_code == 200 and r.json().get("code") == 0, r.text[:80])

    status_path = api_path(status_tpl)
    r = client.get(status_path)
    record("§3.6 GET /device/{id}/status 返回 HTTP 200", r.status_code == 200, r.text[:80])
    status = r.json().get("data") if r.status_code == 200 else None
    check_object("§3.6", samples["3.6"], status)

    for ratio, expected in ((0.1499, 0), (0.15, 1), (0.2999, 1), (0.3, 2), (0.4999, 2), (0.5, 3)):
        actual = risk_level_of(ratio)
        record(f"边界 risk_level_of({ratio}) == {expected}", actual == expected, f"实际 {actual}")

    r = client.get(f"/api/v1/report/daily?device_id=BOUNDARY-EMPTY&date={today_str}")
    empty = r.json().get("data") if r.status_code == 200 else None
    record("边界 空日报 worst_hour 为 null（不误报 0 点）", isinstance(empty, dict) and empty.get("worst_hour") is None, f"实际 {empty.get('worst_hour') if isinstance(empty, dict) else 'N/A'}")
    record("边界 空日报 risk_level == 0", isinstance(empty, dict) and empty.get("risk_level") == 0, f"实际 {empty.get('risk_level') if isinstance(empty, dict) else 'N/A'}")
    record("边界 空日报 session_cnt == 0", isinstance(empty, dict) and empty.get("session_cnt") == 0, f"实际 {empty.get('session_cnt') if isinstance(empty, dict) else 'N/A'}")

print()
print(f"共 {len(PASSED) + len(FAILED)} 项：通过 {len(PASSED)}，失败 {len(FAILED)}")
if FAILED:
    print("失败项：", FAILED)
    sys.exit(1)