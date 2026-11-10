"""Replay verified device-shadow evidence into a loopback backend and check SQLite.

This is a local replay check. It does not verify IoTDA HTTP forwarding, Redis
online state, frontend rendering, or the meaning of bench risk statistics.
Only the HTTP callback writes data; this tool opens SQLite in read-only mode.
"""
import argparse
from datetime import datetime, timedelta, timezone
import ipaddress
import json
from pathlib import Path
import sqlite3
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


FIELDS = (
    "ts", "session_id", "posture_class", "bad_duration_s", "pitch", "roll",
    "motion_var", "battery", "fw_ver", "trigger", "ts_valid",
)
COLUMN_MAP = {field: field for field in FIELDS if field != "ts_valid"}
COLUMN_MAP["trigger"] = "trigger_type"
REQUIRED_COLUMNS = {"device_id", *COLUMN_MAP.values()}
CST = timezone(timedelta(hours=8))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("HTTP redirects are refused; only the selected loopback service is allowed")


def loopback_base(value):
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("--base-url must be an HTTP(S) loopback URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Credentials in --base-url are not allowed")
    if parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("--base-url must contain only the loopback origin")
    try:
        local = ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        local = parsed.hostname.lower() == "localhost"
    if not local:
        raise ValueError("Only localhost or a loopback IP address is allowed")
    parsed.port  # Validate malformed or out-of-range ports before any request.
    return value.rstrip("/")


def load_reports(path, requested_device):
    evidence = json.loads(path.read_text(encoding="utf-8-sig"))
    if evidence.get("matches") is not True:
        raise ValueError("Shadow evidence must have top-level matches=true")
    reports, seen, timestamps = [], {}, {}
    for response in evidence.get("responses", []):
        if response.get("matches") is not True:
            continue
        report = response.get("expected_report")
        if not isinstance(report, dict) or report.get("service_id") != "posture":
            raise ValueError("Matching shadow response has no posture expected_report")
        props = report.get("properties")
        if not isinstance(props, dict) or any(field not in props for field in FIELDS):
            raise ValueError("Expected report must include all eleven posture properties")
        if not isinstance(report.get("event_time"), str):
            raise ValueError("Expected report has no event_time")
        received = response.get("received_message", {})
        if not isinstance(received, dict):
            raise ValueError("Matching response has no decoded shadow object")
        device_id = received.get("object_device_id") or requested_device or "neck-001"
        if not isinstance(device_id, str) or not device_id:
            raise ValueError("Invalid device identity in shadow evidence")
        if requested_device and device_id != requested_device:
            raise ValueError("--device-id disagrees with shadow object_device_id")
        topic_device = response.get("topic_device_id")
        if topic_device and topic_device != device_id:
            raise ValueError("Shadow topic device and object_device_id disagree")
        candidates = [item.get("reported") for item in received.get("shadow", [])
                      if isinstance(item, dict) and item.get("service_id") == "posture"]
        if not any(isinstance(item, dict) and item.get("properties") == props
                   and item.get("event_time") == report["event_time"] for item in candidates):
            raise ValueError("Decoded reported shadow does not match expected_report")
        key = (device_id, props["session_id"], props["ts"])
        canonical = json.dumps(report, sort_keys=True, separators=(",", ":"))
        timestamp_key = (device_id, props["ts"])
        if timestamp_key in timestamps and timestamps[timestamp_key] != canonical:
            raise ValueError("Conflicting evidence reports share device/ts")
        timestamps[timestamp_key] = canonical
        if key in seen:
            if seen[key] != canonical:
                raise ValueError("Conflicting evidence reports share device/session/ts")
            continue
        seen[key] = canonical
        reports.append({"device_id": device_id, "report": report})
    if not reports:
        raise ValueError("No individually matched shadow reports were found")
    # Validate data used by the SQL identity and date query before any HTTP write.
    for item in reports:
        props = item["report"]["properties"]
        if type(props["ts"]) is not int or not 0 <= props["ts"] <= 2147483647:
            raise ValueError("Report ts must be a nonnegative int32 Unix timestamp")
        if not isinstance(props["session_id"], str):
            raise ValueError("Report session_id must be text")
    return reports


def open_database(path):
    if not path.is_file():
        raise ValueError("SQLite database must already exist; start the backend first")
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(posture_event)")}
    missing = sorted(REQUIRED_COLUMNS - columns)
    if missing:
        connection.close()
        raise ValueError("posture_event is missing required columns: " + ", ".join(missing))
    return connection, columns


def expected_row(item):
    props = item["report"]["properties"]
    return {"device_id": item["device_id"],
            **{column: props[field] for field, column in COLUMN_MAP.items()}}


def matching_row(connection, item):
    expected = expected_row(item)
    rows = connection.execute(
        "SELECT * FROM posture_event WHERE device_id = ? AND ts = ?",
        (item["device_id"], expected["ts"]),
    ).fetchall()
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError("Duplicate database rows exist for device/ts; refusing replay")
    actual = dict(rows[0])
    mismatches = {field: {"expected": value, "actual": actual[field]}
                  for field, value in expected.items() if actual[field] != value}
    if mismatches:
        raise ValueError("Database row conflicts with evidence: " + json.dumps(mismatches, ensure_ascii=False))
    return {"all_persisted_fields_match": True,
            "compared_columns": list(expected), "row": actual}


def request_json(opener, base, path, payload=None):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(base + path, data=body,
                      headers={"Content-Type": "application/json"} if body else {},
                      method="GET" if payload is None else "POST")
    with opener.open(request, timeout=15) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("Local HTTP response exceeds the 2 MiB limit")
        result = {"method": request.method, "path": path, "http_status": response.status,
                  "body": json.loads(raw.decode("utf-8-sig"))}
    return result


def check_api_success(response, device_id):
    body = response["body"]
    if not isinstance(body, dict) or body.get("code") != 0:
        raise ValueError("Local REST API returned a non-success application response")
    data = body.get("data")
    if not isinstance(data, dict) or data.get("device_id") != device_id:
        raise ValueError("Local REST API returned an unexpected device identity")
    return data


def run(args, result):
    base = loopback_base(args.base_url)
    reports = load_reports(args.evidence, args.device_id)
    result.update(base_url=base, unique_report_count=len(reports), reports=[], api_checks=[])
    connection, columns = open_database(args.db)
    try:
        result["sqlite_columns"] = sorted(columns)
        result["not_verified_by_database"] = {
            field: {"reason": "No corresponding posture_event column",
                    "column_present": field in columns}
            for field in ("ts_valid", "event_time")
        }
        # Check every candidate first so conflicts never produce a partial replay.
        existing = [matching_row(connection, item) for item in reports]
        opener = build_opener(ProxyHandler({}), NoRedirect())
        for item, previous in zip(reports, existing):
            entry = {**item, "action": "skipped_existing_exact_row" if previous else "replayed",
                     "callback": None, "database": previous}
            result["reports"].append(entry)
            if previous:
                continue
            payload = {"notify_data": {"header": {"device_id": item["device_id"]},
                                       "body": {"services": [item["report"]]}}}
            entry["callback_payload"] = payload
            entry["callback"] = request_json(opener, base, "/api/v1/iotda/push", payload)
            deadline = time.monotonic() + 5
            while True:
                row = matching_row(connection, item)
                if row:
                    entry["database"] = row
                    break
                if time.monotonic() >= deadline:
                    raise ValueError("Callback returned HTTP success but no matching SQLite row was committed")
                time.sleep(0.1)
        for device_id in sorted({item["device_id"] for item in reports}):
            status = request_json(opener, base, "/api/v1/device/" + quote(device_id, safe="") + "/status")
            result["api_checks"].append(status)
            status_data = check_api_success(status, device_id)
            latest = connection.execute(
                "SELECT ts, battery, posture_class FROM posture_event WHERE device_id = ? ORDER BY ts DESC LIMIT 1",
                (device_id,),
            ).fetchone()
            status_expected = {"latest_ts": latest["ts"], "battery": latest["battery"],
                               "latest_posture_class": latest["posture_class"]}
            status["matches_database_latest"] = all(status_data.get(k) == v for k, v in status_expected.items())
            if not status["matches_database_latest"]:
                raise ValueError("Device status API does not match the latest database event")
            dates = sorted({datetime.fromtimestamp(item["report"]["properties"]["ts"], CST).date().isoformat()
                            for item in reports if item["device_id"] == device_id})
            for date in dates:
                query = urlencode({"device_id": device_id, "date": date})
                daily = request_json(opener, base, "/api/v1/report/daily?" + query)
                daily["risk_semantics_accepted"] = False
                result["api_checks"].append(daily)
                data = check_api_success(daily, device_id)
                if data.get("date") != date:
                    raise ValueError("Daily report API returned an unexpected date")
        result["passed"] = True
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True, help="Verified *.shadow-validation.json")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--device-id", help="Expected device ID; defaults to the shadow identity or neck-001")
    parser.add_argument("--db", type=Path, required=True, help="Existing SQLite file used by the local backend")
    parser.add_argument("--output", type=Path, required=True, help="Detailed JSON evidence output")
    args = parser.parse_args()
    if args.output.resolve() in (args.db.resolve(), args.evidence.resolve()):
        parser.error("--output must not overwrite the database or source evidence")
    result = {
        "passed": False, "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "evidence": str(args.evidence.resolve()), "database": str(args.db.resolve()),
        "scope": "Verified device-shadow report replayed to the local backend; SQLite and REST checked",
        "limitations": ["Does not verify IoTDA-to-HTTP forwarding or frontend rendering",
                        "Does not accept Redis online/session/dedup behavior",
                        "Bench class=3 data does not validate posture or risk calculations",
                        "HTTP 200 alone is not persistence evidence"],
        "errors": [],
    }
    try:
        run(args, result)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, URLError, HTTPError) as exc:
        result["errors"].append(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": result["passed"], "evidence_output": str(args.output),
                      "unique_reports": result.get("unique_report_count", 0),
                      "errors": result["errors"]}, ensure_ascii=False))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
