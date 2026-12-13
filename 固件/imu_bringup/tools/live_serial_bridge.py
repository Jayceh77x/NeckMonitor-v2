"""Read real IMU serial data and relay firmware REPORT_JSON to the local backend.

This bridge never creates posture reports from CSV samples. CSV is diagnostic
only; the unchanged firmware creates the eleven-property reporting payload.
SQLite is opened read-only to verify the backend committed every forwarded row.
"""
import argparse
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from check_local_backend import (FIELDS, NoRedirect, loopback_base, matching_row,
                                 open_database, request_json)


DEFAULT_RUNTIME = Path("D:/Espressif/local-integration/neckmonitor")
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
ALLOWED_ORIGINS = {"http://127.0.0.1:5173", "http://localhost:5173"}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def restore_quiet(port_name, baud=115200, timeout=5.0):
    """Restore quiet diagnostics without resetting native USB; require a fresh acknowledgement."""
    import serial

    deadline = time.monotonic() + timeout
    last_error = "Serial port was not available"
    while time.monotonic() < deadline:
        port = serial.Serial(port=None, baudrate=baud, timeout=0.2, write_timeout=1)
        try:
            port.port = port_name
            port.dtr = False
            port.rts = False
            port.open()
            port.reset_input_buffer()
            if port.write(b"q\n") != 2:
                raise OSError("Partial quiet command write")
            port.flush()
            received = bytearray()
            while time.monotonic() < deadline:
                received.extend(port.read(4096))
                if re.search(rb"\bPOWER DIAGNOSTICS=0\b", received):
                    return
                if len(received) > 8192:
                    del received[:-4096]
            raise TimeoutError("Quiet command sent, but firmware did not acknowledge POWER DIAGNOSTICS=0")
        except (serial.SerialException, OSError) as exc:
            last_error = str(exc)
        finally:
            port.close()
        time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
    raise TimeoutError("Quiet mode was not confirmed on " + port_name + ": " + last_error)


def parse_sample(line):
    """Return a diagnostic sample, or None for non-CSV/invalid rows."""
    fields = line.strip().split(",")
    if len(fields) != 18:
        return None
    try:
        uptime = int(fields[0])
        raw = [int(value) for value in fields[1:7]]
        calibrated, valid = int(fields[7]), int(fields[8])
        values = [float(value) for value in fields[9:17]]
        usable = int(fields[17])
    except ValueError:
        return None
    if (uptime <= 0 or calibrated not in (0, 1) or valid not in (0, 1)
            or usable not in (0, 1) or any(not -32768 <= value <= 32767 for value in raw)
            or not math.isfinite(values[7]) or not 0 <= values[7] <= 4):
        return None
    angle_valid = bool(calibrated and valid and all(math.isfinite(value) for value in values[:7]))
    return {
        "uptime_us": uptime, "angle_valid": angle_valid,
        "pitch_rel_deg": values[2] if angle_valid else None,
        "roll_rel_deg": values[3] if angle_valid else None,
        "ax_g": raw[0] * 0.000061, "ay_g": raw[1] * 0.000061,
        "az_g": raw[2] * 0.000061, "acc_norm_g": values[7],
        "received_at_utc": utc_now(), "calibrated": bool(calibrated),
    }


def validate_report(payload, device_id="neck-001"):
    """Accept exactly the real, frozen eleven-field posture report shape."""
    if not isinstance(payload, dict) or set(payload) != {"services"}:
        raise ValueError("REPORT_JSON must contain only services")
    services = payload["services"]
    if not isinstance(services, list) or len(services) != 1:
        raise ValueError("Exactly one posture service is required")
    report = services[0]
    if (not isinstance(report, dict) or set(report) != {"service_id", "properties", "event_time"}
            or report["service_id"] != "posture"):
        raise ValueError("Invalid posture service or event_time")
    props = report["properties"]
    if not isinstance(props, dict) or set(props) != set(FIELDS):
        raise ValueError("All eleven frozen posture properties are required")
    ranges = {"ts": (0, 2147483647), "posture_class": (0, 3),
              "bad_duration_s": (0, 65535), "pitch": (-18000, 18000),
              "roll": (-18000, 18000), "motion_var": (0, 32767),
              "trigger": (1, 4), "ts_valid": (1, 1)}
    for key, (lower, upper) in ranges.items():
        if type(props[key]) is not int or not lower <= props[key] <= upper:
            raise ValueError("Invalid integer property: " + key)
    battery = props["battery"]
    if type(battery) is not int or not (0 <= battery <= 100 or battery == 255):
        raise ValueError("Invalid battery")
    if not isinstance(props["session_id"], str) or not re.fullmatch(r"[0-9a-fA-F]{12}", props["session_id"]):
        raise ValueError("Invalid session_id")
    if (not isinstance(props["fw_ver"], str) or len(props["fw_ver"]) > 16
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", props["fw_ver"])):
        raise ValueError("Invalid firmware semantic version")
    event_time = report["event_time"]
    if not isinstance(event_time, str) or not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", event_time):
        raise ValueError("Invalid UTC event_time")
    parsed = datetime.strptime(event_time, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    if int(parsed.timestamp()) != props["ts"]:
        raise ValueError("event_time disagrees with genuine device ts")
    # Force strict, portable JSON before persistence or HTTP forwarding.
    json.dumps(payload, allow_nan=False)
    return {"device_id": device_id, "report": deepcopy(report)}


def canonical(item):
    return json.dumps({key: item[key] for key in ("device_id", "report")},
                      sort_keys=True, separators=(",", ":"), allow_nan=False)


def forward_verified(item, database, base_url, opener=None, verify_seconds=5.0):
    """Write only through HTTP; require an exact, unique committed SQLite row."""
    connection, _ = open_database(database)
    try:
        existing = matching_row(connection, item)
        if existing:
            return existing["row"], "skipped_existing_exact_row"
        payload = {"notify_data": {"header": {"device_id": item["device_id"]},
                                   "body": {"services": [item["report"]]}}}
        opener = opener or build_opener(ProxyHandler({}), NoRedirect())
        request_json(opener, base_url, "/api/v1/iotda/push", payload)
        deadline = time.monotonic() + verify_seconds
        while True:
            committed = matching_row(connection, item)
            if committed:
                return committed["row"], "forwarded_and_database_verified"
            if time.monotonic() >= deadline:
                raise ValueError("HTTP callback completed but no exact SQLite row was committed")
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    finally:
        connection.close()


class Bridge:
    def __init__(self, port="COM14", baud=115200, base_url="http://127.0.0.1:8080",
                 runtime=DEFAULT_RUNTIME, database=None, auto_sync=True, interval=65.0):
        self.port, self.baud = port, baud
        self.base_url = loopback_base(base_url)
        self.runtime = Path(runtime)
        self.database = Path(database) if database else self.runtime / "data/bench.db"
        self.auto_sync = auto_sync
        self.interval = max(65.0, interval)
        for name in ("data", "logs"):
            (self.runtime / name).mkdir(parents=True, exist_ok=True)
        self.state_file = self.runtime / "data/live-bridge-state.json"
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.queue = deque()
        self.sample_mono = None
        self.valid_count = 0
        self.valid_since = None
        self.previous_uptime = None
        self.manual_request = False
        self.awaiting_report = False
        self.request_mono = None
        self.last_request_unix = 0.0
        self.connection_started = None
        self.connection_samples = 0
        self.state = {
            "schema_version": 1, "device_id": "neck-001",
            "serial": {"connected": False, "port": port, "last_sample_age_s": None,
                       "last_error": None, "samples_received": 0, "read_rate_hz": None},
            "calibration": {"calibrated": False, "progress_s": 0, "required_s": 30},
            "sample": None,
            "report": {"pending": False, "last_request_at_utc": None,
                       "last_forwarded": None, "forwarded_count": 0, "last_error": None},
            "updated_at_utc": utc_now(),
        }
        self._load()

    def _load(self):
        if not self.state_file.exists():
            return
        saved = json.loads(self.state_file.read_text(encoding="utf-8-sig"))
        if saved.get("schema_version") != 1:
            raise ValueError("Unsupported persisted live bridge schema")
        for item in saved.get("pending", []):
            verified = validate_report({"services": [item["report"]]}, "neck-001")
            if item.get("device_id") != "neck-001":
                raise ValueError("Persisted pending report has an unexpected device identity")
            verified["source"] = "recovered_pending"
            self.queue.append(verified)
        report = self.state["report"]
        report["last_forwarded"] = saved.get("last_forwarded")
        report["forwarded_count"] = int(saved.get("forwarded_count", 0))
        report["last_request_at_utc"] = saved.get("last_request_at_utc")
        if report["last_request_at_utc"]:
            self.last_request_unix = datetime.fromisoformat(report["last_request_at_utc"]).timestamp()
        report["pending"] = bool(self.queue)

    def _save(self):
        """Called under the state lock; atomic replace keeps retries across restarts."""
        report = self.state["report"]
        saved = {"schema_version": 1, "pending": list(self.queue),
                 "last_forwarded": report["last_forwarded"],
                 "forwarded_count": report["forwarded_count"],
                 "last_request_at_utc": report["last_request_at_utc"]}
        temporary = self.state_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(saved, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.state_file)

    def status(self):
        with self.lock:
            result = deepcopy(self.state)
            age = None if self.sample_mono is None else max(0.0, time.monotonic() - self.sample_mono)
            result["serial"]["last_sample_age_s"] = None if age is None else round(age, 3)
            if self.connection_started is not None:
                elapsed = time.monotonic() - self.connection_started
                result["serial"]["read_rate_hz"] = round(self.connection_samples / elapsed, 2) if elapsed > 0 else None
            if not result["serial"]["connected"] or age is None or age > 2:
                result["calibration"]["calibrated"] = False
                if result["sample"]:
                    result["sample"]["angle_valid"] = False
                    result["sample"]["pitch_rel_deg"] = None
                    result["sample"]["roll_rel_deg"] = None
            result["report"]["pending"] = self.awaiting_report or self.manual_request or bool(self.queue)
            result["report"]["pending_forward_count"] = len(self.queue)
            result["updated_at_utc"] = utc_now()
            return result

    def request_sync(self):
        with self.lock:
            self.manual_request = True
        return {"accepted": True, "minimum_interval_s": self.interval,
                "message": "Queued for fresh calibrated samples; firmware also requires network and genuine time"}

    def _disconnect(self, error):
        with self.lock:
            self.state["serial"].update(connected=False, last_error=str(error))
            self.state["calibration"].update(calibrated=False, progress_s=0)
            self.state["sample"] = None
            self.sample_mono = self.valid_since = self.previous_uptime = None
            self.connection_started = None
            self.connection_samples = 0
            self.valid_count = 0

    def receive_line(self, line):
        line = ANSI.sub("", line).strip()
        sample = parse_sample(line)
        now = time.monotonic()
        if sample:
            with self.lock:
                uptime = sample["uptime_us"]
                previous = self.previous_uptime
                continuous = ((previous is None or 0 < uptime - previous <= 75000)
                              and (self.sample_mono is None or now - self.sample_mono <= 0.2))
                if not continuous or not sample["angle_valid"]:
                    self.valid_count, self.valid_since = 0, None
                if sample["angle_valid"]:
                    self.valid_count += 1
                    if self.valid_since is None:
                        self.valid_since = now
                self.previous_uptime = uptime
                self.sample_mono = now
                self.connection_samples += 1
                self.state["serial"]["samples_received"] += 1
                calibrated = sample.pop("calibrated")
                self.state["sample"] = sample
                self.state["calibration"]["calibrated"] = calibrated
                if calibrated:
                    self.state["calibration"]["progress_s"] = 30
                elif previous is not None and uptime < previous:
                    self.state["calibration"]["progress_s"] = 0
            return
        match = re.search(r"CALIBRATING: keep STILL (\d+)/(\d+) seconds", line)
        if match:
            with self.lock:
                self.state["calibration"].update(calibrated=False, progress_s=int(match[1]), required_s=int(match[2]))
        marker = "REPORT_JSON "
        if marker in line:
            try:
                item = validate_report(json.loads(line.split(marker, 1)[1]))
                # Ignore old native-USB FIFO output and reports created before
                # this process requested a fresh sync. Recovery is a separate path.
                with self.lock:
                    ts = item["report"]["properties"]["ts"]
                    if (not self.awaiting_report or self.request_mono is None
                            or ts < self.last_request_unix - 2
                            or not time.time() - 180 <= ts <= time.time() + 30):
                        raise ValueError("No current sync request, or report predates this process request")
                item["source"] = "live_serial_sync"
                self.enqueue(item)
            except (ValueError, TypeError, KeyError) as exc:
                with self.lock:
                    self.state["report"]["last_error"] = "Rejected firmware report: " + str(exc)
                print("Rejected firmware report: " + str(exc), flush=True)

    def enqueue(self, item):
        with self.lock:
            props = item["report"]["properties"]
            for queued in self.queue:
                if queued["device_id"] == item["device_id"] and queued["report"]["properties"]["ts"] == props["ts"]:
                    if canonical(queued) != canonical(item):
                        raise ValueError("Conflicting serial reports share device/ts")
                    self.awaiting_report = False
                    return
            if len(self.queue) >= 200:
                raise ValueError("Pending queue reached 200 reports; repair backend before requesting more")
            self.queue.append(item)
            # Persist before the HTTP worker sees the report.
            try:
                self._save()
            except OSError:
                self.queue.pop()
                raise
            self.awaiting_report = False
            self.wake.set()
            print("Received genuine REPORT_JSON ts=" + str(props["ts"]), flush=True)

    def _maybe_request(self, serial_port):
        now = time.monotonic()
        with self.lock:
            window_ready = (self.valid_count >= 101 and self.valid_since is not None
                            and now - self.valid_since >= 4.9 and self.sample_mono is not None
                            and now - self.sample_mono <= 0.2)
            due = time.time() - self.last_request_unix >= self.interval
            no_pending_device_request = not self.awaiting_report or self.request_mono is None or now - self.request_mono >= 120
            if not (window_ready and due and no_pending_device_request and len(self.queue) < 200
                    and (self.auto_sync or self.manual_request)):
                return
            # Reserve before writing; reconnect or process restart cannot flood syncs.
            self.state["report"]["last_request_at_utc"] = utc_now()
            self.last_request_unix = time.time()
            self.request_mono = now
            self.awaiting_report = True
            self.manual_request = False
            self._save()
        serial_port.write(b"s\n")
        serial_port.flush()
        print("Requested fresh firmware sync; minimum interval " + str(self.interval) + " seconds", flush=True)

    def serial_loop(self):
        import serial
        log_path = self.runtime / "logs" / ("live-serial-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".log")
        with log_path.open("a", encoding="utf-8", buffering=1) as raw_log:
            while not self.stop.is_set():
                port = None
                try:
                    # Configure both modem signals before opening native USB; no reset.
                    port = serial.Serial(port=None, baudrate=self.baud, timeout=0.25, write_timeout=2)
                    port.dtr = False
                    port.rts = False
                    port.port = self.port
                    port.open()
                    port.reset_input_buffer()
                    # The live preview explicitly opts into diagnostic CSV on Eco firmware.
                    # Older firmware ignores v/q; USB-connected preview is not a power test.
                    if port.write(b"v\n") != 2:
                        raise OSError("Could not enable diagnostic CSV")
                    port.flush()
                    with self.lock:
                        self.state["serial"].update(connected=True, last_error=None)
                        self.connection_started = time.monotonic()
                    print("Serial connected without reset: " + self.port, flush=True)
                    buffer = bytearray()
                    while not self.stop.is_set():
                        data = port.read(max(1, min(port.in_waiting, 8192)))
                        if data:
                            buffer.extend(data)
                            while b"\n" in buffer:
                                line, _, remainder = buffer.partition(b"\n")
                                buffer = bytearray(remainder)
                                decoded = line.decode("utf-8", errors="replace")
                                if "Manual sync: type s" in decoded:
                                    if port.write(b"v\n") != 2:
                                        raise OSError("Could not enable CSV after device boot")
                                    port.flush()
                                raw_log.write(decoded + "\n")
                                self.receive_line(decoded)
                            if len(buffer) > 65536:
                                buffer.clear()
                                raise ValueError("Serial line exceeded 64 KiB; reconnecting")
                        self._maybe_request(port)
                except (serial.SerialException, OSError, ValueError) as exc:
                    self._disconnect(exc)
                    print("Serial unavailable: " + str(exc), flush=True)
                finally:
                    if port is not None:
                        if port.is_open:
                            try:
                                port.write(b"q\n")
                                port.flush()
                            except (serial.SerialException, OSError):
                                pass
                        port.close()
                self.stop.wait(2)
        self._disconnect("Bridge stopped")

    def forwarding_loop(self):
        backoff = 2.0
        while not self.stop.is_set():
            with self.lock:
                item = deepcopy(self.queue[0]) if self.queue else None
            if item is None:
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            try:
                row, action = forward_verified(item, self.database, self.base_url)
                props = item["report"]["properties"]
                with self.lock:
                    self.queue.popleft()
                    report = self.state["report"]
                    previous_report = deepcopy(report)
                    report["last_forwarded"] = {key: props[key] for key in ("ts", "session_id", "pitch", "roll", "motion_var")}
                    report["last_forwarded"].update(stored_at_utc=utc_now(), event_id=row.get("id"),
                                                   action=action, source=item.get("source", "live_serial_sync"))
                    report["forwarded_count"] += 1
                    report["last_error"] = None
                    try:
                        self._save()
                    except OSError:
                        self.queue.appendleft(item)
                        self.state["report"] = previous_report
                        raise
                print("Backend row verified ts=" + str(props["ts"]) + " action=" + action, flush=True)
                backoff = 2.0
            except (ValueError, TypeError, KeyError, OSError, sqlite3.Error, URLError) as exc:
                with self.lock:
                    self.state["report"]["last_error"] = str(exc)
                print("Forward pending (no repeated device request): " + str(exc), flush=True)
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 30)


def make_handler(bridge):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def send_json(self, code, value):
            body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            origin = self.headers.get("Origin")
            if origin in ALLOWED_ORIGINS:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            origin = self.headers.get("Origin")
            if origin and origin not in ALLOWED_ORIGINS:
                self.send_json(403, {"error": "Origin is not allowed"})
                return False
            return True

        def do_GET(self):
            if not self.allowed():
                return
            if self.path == "/status":
                self.send_json(200, bridge.status())
            elif self.path == "/health":
                self.send_json(200, {"ok": True, "service": "neckmonitor-local-serial-bridge", "schema_version": 1})
            else:
                self.send_json(404, {"error": "Not found"})

        def do_POST(self):
            if not self.allowed():
                return
            if self.path != "/sync":
                self.send_json(404, {"error": "Not found"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                size = -1
            if size < 0 or size > 1024:
                self.send_json(413, {"error": "Body limit is 1024 bytes"})
                return
            if size:
                self.rfile.read(size)
            self.send_json(202, bridge.request_sync())

        def do_OPTIONS(self):
            if not self.allowed():
                return
            self.send_response(204)
            origin = self.headers.get("Origin")
            if origin in ALLOWED_ORIGINS:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="COM14")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--runtime", type=Path, default=DEFAULT_RUNTIME)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--http-port", type=int, default=8765)
    parser.add_argument("--interval", type=float, default=65.0)
    parser.add_argument("--no-auto-sync", action="store_true")
    parser.add_argument("--duration", type=float, help="Stop after this many seconds; normally runs continuously")
    parser.add_argument("--quiet-only", action="store_true",
                        help="Send q without reset, require firmware acknowledgement, then exit")
    args = parser.parse_args()
    if args.quiet_only:
        try:
            restore_quiet(args.port, args.baud)
        except (OSError, ValueError) as exc:
            print("Quiet restore failed: " + str(exc), flush=True)
            return 1
        print("Firmware confirmed quiet mode on " + args.port + "; no reset requested.", flush=True)
        return 0
    bridge = Bridge(args.port, args.baud, args.base_url, args.runtime, args.db,
                    not args.no_auto_sync, args.interval)
    server = ThreadingHTTPServer(("127.0.0.1", args.http_port), make_handler(bridge))
    server.daemon_threads = True
    workers = [threading.Thread(target=bridge.serial_loop, name="serial-reader", daemon=True),
               threading.Thread(target=bridge.forwarding_loop, name="http-forwarder", daemon=True),
               threading.Thread(target=server.serve_forever, name="diagnostic-api", daemon=True)]
    for worker in workers:
        worker.start()
    print("Diagnostic API: http://127.0.0.1:" + str(args.http_port) + "/status", flush=True)
    print("Bench only: serial angles are relative to calibration; no risk/clinical acceptance", flush=True)
    try:
        bridge.stop.wait(args.duration)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stop.set()
        bridge.wake.set()
        server.shutdown()
        server.server_close()
        for worker in workers:
            worker.join(timeout=3)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
