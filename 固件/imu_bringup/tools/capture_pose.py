"""Record one manually labeled NeckMonitor clip from the USB serial console."""

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import statistics
import time

import serial
from serial.tools import list_ports

from capture_wifi_test import ANSI, HEADER
from live_serial_bridge import parse_sample


ROOT = Path(__file__).resolve().parents[2] / "_tmp" / "pose-capture"


def select_port(parser, requested):
    if requested:
        return requested
    ports = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x303A, 0x1001)]
    if len(ports) != 1:
        parser.error("Connect one XIAO by USB or specify its serial port with --port.")
    return ports[0]


def identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", value):
        raise argparse.ArgumentTypeError("Use 1–32 letters, digits, underscores or hyphens.")
    return value


def capture(port, duration_s, settle_s, calibration_timeout_s=90):
    rows = []
    previous_uptime = None
    ready_at = None
    deadline = time.monotonic() + calibration_timeout_s
    while time.monotonic() < deadline:
        line = port.readline()
        if not line.endswith(b"\n"):
            continue
        decoded = ANSI.sub("", line.decode("ascii", "replace")).strip()
        sample = parse_sample(decoded)
        if sample is None:
            continue
        uptime = sample["uptime_us"]
        if previous_uptime is not None and uptime <= previous_uptime:
            raise ValueError("Board timing restarted during the clip. Recalibrate and record a new clip.")
        previous_uptime = uptime
        if not sample["calibrated"]:
            continue
        if ready_at is None:
            ready_at = time.monotonic() + settle_s
            deadline = ready_at + duration_s
            print(f"Calibration ready. Hold the selected pose for {settle_s + duration_s:g} s.", flush=True)
        if ready_at <= time.monotonic() < deadline:
            rows.append(decoded.split(","))
    if len(rows) < 2:
        raise ValueError("No complete clip. Check the IMU connection and hold still for calibration.")
    return rows


def write_clip(folder, args, rows):
    times = [int(row[0]) for row in rows]
    intervals = [current - previous for previous, current in zip(times, times[1:])]
    span = (times[-1] - times[0]) / 1e6
    summary = {
        "participant_id": args.participant,
        "recording_session": args.session,
        "clip_id": args.clip,
        "label": args.label,
        "kind": args.kind,
        "requested_s": args.seconds,
        "samples": len(rows),
        "duration_s": round(span, 3),
        "mean_hz": round((len(rows) - 1) / span, 2),
        "median_interval_ms": round(statistics.median(intervals) / 1000, 3),
        "max_gap_ms": round(max(intervals) / 1000, 3),
        "gaps_over_75_ms": sum(interval > 75000 for interval in intervals),
        "valid_angle_rows": sum(row[8] == "1" for row in rows),
        "saved_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    folder.mkdir(parents=True, exist_ok=False)
    with (folder / "samples.csv").open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["participant_id", "recording_session", "clip_id", "label", *HEADER])
        for row in rows:
            writer.writerow([args.participant, args.session, args.clip, args.label, *row])
    (folder / "quality.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="Board serial port. Auto-detects a single ESP32 USB Serial/JTAG device.")
    for field in ("participant", "session", "clip", "label"):
        parser.add_argument(f"--{field}", required=True, type=identifier)
    parser.add_argument("--seconds", type=float, default=15)
    parser.add_argument("--kind", choices=("pilot", "training"), default="pilot")
    args = parser.parse_args()
    if not 2 <= args.seconds <= 120:
        parser.error("--seconds must be between 2 and 120.")
    args.port = select_port(parser, args.port)
    folder = ROOT / args.kind / args.participant / args.session / f"{args.clip}-{args.label}"
    if folder.exists():
        parser.error(f"Clip already exists: {folder}. Use another --clip ID.")
    try:
        with serial.Serial(baudrate=115200, timeout=0.25, write_timeout=2) as port:
            port.dtr = False
            port.rts = False
            port.port = args.port
            port.open()
            port.reset_input_buffer()
            port.write(b"v\n")
            try:
                print("Waiting for calibrated 18-column IMU data.", flush=True)
                rows = capture(port, args.seconds, settle_s=2)
            finally:
                try:
                    port.write(b"q\n")
                except serial.SerialException:
                    pass
        print(json.dumps(write_clip(folder, args, rows), ensure_ascii=False))
        print(folder)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Capture failed: {error}\n")


if __name__ == "__main__":
    main()
