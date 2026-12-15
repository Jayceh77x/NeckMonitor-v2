"""Verify and replay a board Flash archive received over BLE, without extraction."""

import argparse
import hashlib
import json
import math
import re
import struct
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from statistics import median

from acceptance import intervals, overlap
from analysis import timing
from replay import parse_capture

FRAME = struct.Struct("<Q6h3Bx8f")
LIMITS = [.000501] * 4 + [.000051] * 3 + [.0000051]
REQUIRED = {"samples.bin", "verified.json", "连续动作.csv", "无线采集.log", "动作时间表.txt"}


def verify_frames(binary, rows):
    if len(binary) != len(rows) * FRAME.size:
        raise ValueError("Binary frame count differs from CSV")
    for index, (row, frame) in enumerate(zip(rows, FRAME.iter_unpack(binary), strict=True), 2):
        integers_match = tuple(map(int, row[:9])) == frame[:9] and int(row[-1]) == frame[9]
        csv_angles = [float(value) for value in row[9:16]]
        raw_angles = frame[10:17]
        if frame[8]:
            angles_match = all(
                math.isfinite(csv_value) and math.isfinite(raw_value)
                and abs(csv_value - raw_value) <= tolerance
                for csv_value, raw_value, tolerance in zip(csv_angles, raw_angles, LIMITS[:7])
            )
        else:
            angles_match = all(math.isnan(value) for value in csv_angles)
        csv_norm = float(row[16])
        floats_match = angles_match and math.isfinite(csv_norm) and math.isfinite(frame[17]) and abs(
            csv_norm - frame[17]
        ) <= LIMITS[-1]
        if not (integers_match and floats_match):
            raise ValueError(f"Binary and CSV differ on CSV row {index}")


def analyze_archive(path, anchor, *, include_csv=False, member_root=None):
    with zipfile.ZipFile(path) as archive:
        selected = {}
        for member in archive.infolist():
            member_path = PurePosixPath(member.filename)
            if member_root is not None and member_path.parent.as_posix() != member_root:
                continue
            name = member_path.name
            if member.is_dir() or name not in REQUIRED:
                continue
            if name in selected or not 0 < member.file_size <= 2_000_000:
                raise ValueError("Duplicate or oversized archive member")
            selected[name] = archive.read(member)
    if set(selected) != REQUIRED:
        raise ValueError("Incomplete archive")
    raw, data = selected["samples.bin"], selected["连续动作.csv"]
    meta = json.loads(selected["verified.json"])
    crc = f"{zlib.crc32(raw):08x}"
    if hashlib.sha256(raw).hexdigest() != meta["sha256"] or crc != meta["crc"]:
        raise ValueError("Binary hash or CRC mismatch")
    rows, frames, clocks, gaps = parse_capture(data)
    if len(rows) != meta["count"]:
        raise ValueError("Metadata count differs from CSV")
    verify_frames(raw, rows)
    log = selected["无线采集.log"].decode("utf-8-sig").splitlines()
    if [line for line in log if re.match(r"^[0-9]+,", line)] != [",".join(row) for row in rows]:
        raise ValueError("Reconstructed wireless log differs from CSV")

    timed = timing(frames, clocks, anchor)
    ticks = [clock - clocks[0] for clock in clocks]
    runs, _ = intervals(timed["points"], ticks)
    table = selected["动作时间表.txt"].decode("utf-8-sig").split("现场观察或手动估计")[0]
    prompts = []
    for match in re.finditer(r"^([^\t\r\n]+)\t(\d+)–(\d+) s\tCSV (\d+)–(\d+) 行", table, re.M):
        label = match[1]
        start, end, first, last = map(int, match.groups()[1:])
        if not (0 <= start < end and 2 <= first <= last <= len(rows) + 1):
            raise ValueError("Prompt table has an invalid time or CSV range")
        group = frames[first - 2:last - 1]
        prompts.append({
            "prompt": label, "start_s": start, "end_s": end,
            "median_pitch_rel_deg": median(f["pitch_rel_deg"] for f in group),
            "median_roll_rel_deg": median(f["roll_rel_deg"] for f in group),
            "counted_overlap_s": sum(overlap(start * 1_000_000, end * 1_000_000, r["start"], r["end"]) for r in runs) / 1e6,
        })
    if not prompts:
        raise ValueError("Prompt table has no intervals")
    first_offset = (clocks[0] - meta["start_us"]) / 1e6
    last_offset = (clocks[-1] - meta["start_us"]) / 1e6
    quality_reasons = []
    if meta.get("state") != "saved":
        quality_reasons.append("recording_not_saved")
    if meta.get("drops") != 0:
        quality_reasons.append("dropped_frames")
    if max(gaps) > 75:
        quality_reasons.append("sample_gap_over_75ms")
    if first_offset > .075 or last_offset < 149.925:
        quality_reasons.append("incomplete_150s_coverage")
    quality = {
        "state": meta.get("state"), "drops": meta.get("drops"),
        "first_frame_offset_s": first_offset, "last_frame_offset_s": last_offset,
        "publishable": not quality_reasons, "reasons": quality_reasons,
    }
    tail = frames[-100:]
    return {
        "frames": len(rows), "csv_sha256": hashlib.sha256(data).hexdigest(),
        "quality": quality,
        "binary_crc": crc, "binary_csv_matches": len(rows), "duration_s": ticks[-1] / 1e6,
        "median_gap_ms": median(gaps), "max_gap_ms": max(gaps),
        "manual_mark_count": len(meta["events"]["marks"]), "time_basis": meta["events"]["clock"],
        "recording_start_wall_estimate_ms": meta["wall_ms"], "comparison": "prompt_schedule_only",
        "last_100_samples_median_pitch_rel_deg": median(f["pitch_rel_deg"] for f in tail),
        "last_100_samples_median_roll_rel_deg": median(f["roll_rel_deg"] for f in tail),
        "last_100_samples_roll_range_deg": [min(f["roll_rel_deg"] for f in tail), max(f["roll_rel_deg"] for f in tail)],
        "prompts": prompts, "episodes_us": runs, "analysis": timed,
        **({"_csv": data} if include_csv else {}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--anchor-lines", nargs=2, type=int, default=[42, 121])
    args = parser.parse_args()
    if args.archive.resolve() == args.output.resolve():
        parser.error("Output must be separate from the source")
    try:
        result = analyze_archive(args.archive, args.anchor_lines)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{result['binary_csv_matches']} frames verified against binary")
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        parser.exit(1, f"BLE archive refused: {error}\n")


if __name__ == "__main__":
    main()
