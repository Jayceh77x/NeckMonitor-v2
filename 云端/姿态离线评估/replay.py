"""Audit one source-bound capture and export exploratory posture replay."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median


COLUMNS = (
    "uptime_us ax_raw ay_raw az_raw gx_raw gy_raw gz_raw calibrated angle_valid "
    "pitch_deg roll_deg pitch_rel_deg roll_rel_deg gx_dps gy_dps gz_dps acc_norm_g acc_usable"
).split()
WINDOW_FIELDS = (
    "first_csv_line", "last_csv_line", "start_s", "last_frame_s", "valid_frames",
    "recorded_prompt", "median_roll_drop_deg", "angle_band_assuming_worn",
)


def read_recording(source, manifest):
    inputs = {name: (source / name).read_bytes() for name in manifest["sha256"]}
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in inputs.items()}
    if hashes != manifest["sha256"]:
        mismatches = [name for name in hashes if hashes[name] != manifest["sha256"][name]]
        raise ValueError(f"Source differs from manifest: {', '.join(mismatches)}")

    rows, frames, clocks, gaps = parse_capture(inputs["连续动作.csv"])
    serial_rows = csv.reader(inputs["串口.log"].decode("utf-8-sig").splitlines())
    serial_capture = [
        row for row in serial_rows
        if row and row[0].isascii() and row[0].isdigit()
        and clocks[0] <= int(row[0]) <= clocks[-1]
    ]
    if rows != serial_capture:
        raise ValueError("CSV rows differ from the matching uptime span of the serial capture")

    audit = {
        "source_sha256": hashes,
        "frames": len(frames),
        "serial_exact_rows": len(serial_capture),
        "elapsed_s": (clocks[-1] - clocks[0]) / 1_000_000,
        "sample_rate_hz": (len(frames) - 1) * 1000 / sum(gaps),
        "median_interval_ms": median(gaps),
        "max_interval_ms": max(gaps),
        "intervals_over_75_ms": sum(gap > 75 for gap in gaps),
        "flag_counts": {
            flag: sum(frame[flag] == 1 for frame in frames)
            for flag in ("calibrated", "angle_valid", "acc_usable")
        },
        "nonfinite_by_column": {
            column: sum(not math.isfinite(frame[column]) for frame in frames)
            for column in COLUMNS
        },
    }
    return frames, clocks, audit


def parse_capture(content):
    header, *rows = csv.reader(content.decode("utf-8-sig").splitlines(), strict=True)
    if header != COLUMNS or len(rows) < 2 or any(len(row) != len(header) for row in rows):
        raise ValueError("Unexpected CSV columns or row count")
    clocks = [int(row[0]) for row in rows]
    gaps = [(right - left) / 1000 for left, right in zip(clocks, clocks[1:])]
    if min(gaps) <= 0:
        raise ValueError("Device uptime must strictly increase")

    frames = [dict(zip(header, map(float, row), strict=True)) for row in rows]
    if any(
        frame[flag] not in (0, 1)
        for frame in frames for flag in ("calibrated", "angle_valid", "acc_usable")
    ):
        raise ValueError("Unexpected IMU validity flag")
    return rows, frames, clocks, gaps


def valid_angles(frame):
    return (
        frame["calibrated"] == frame["angle_valid"] == 1
        and all(math.isfinite(frame[axis]) for axis in ("roll_rel_deg", "pitch_rel_deg"))
    )


def replay(frames, clocks, manifest):
    labels = []
    summaries = []
    for segment in manifest["segments"]:
        first, last = segment["first_line"], segment["last_line"]
        if first != len(labels) + 2 or not first <= last <= len(frames) + 1:
            raise ValueError("Prompt rows must be consecutive and within the capture")
        labels.extend([segment["prompt"]] * (last - first + 1))
        chunk = frames[first - 2:last - 1]
        # The middle half excludes prompt edges for waveform inspection only.
        quarter = len(chunk) // 4
        middle = chunk[quarter:len(chunk) - quarter]
        angles = [frame for frame in middle if valid_angles(frame)]
        summaries.append({
            **segment,
            "middle_valid_frames": len(angles),
            **{
                f"middle_median_{axis}": round(median(frame[axis] for frame in angles), 3)
                if angles else None
                for axis in ("roll_rel_deg", "pitch_rel_deg")
            },
        })
    if len(labels) != len(frames):
        raise ValueError("Prompt rows must cover the entire capture")

    first, last = manifest["anchor_lines"]
    if not 2 <= first <= last <= len(frames) + 1:
        raise ValueError("Invalid anchor lines")
    anchor = frames[first - 2:last - 1]
    if not all(map(valid_angles, anchor)):
        raise ValueError("Wear reference includes invalid angles")
    reference = median(frame["roll_rel_deg"] for frame in anchor)

    windows = []
    for start in range(last - 1, len(frames), 20):
        stop = min(start + 20, len(frames))
        roll_delta = [
            (reference - frame["roll_rel_deg"] + 180) % 360 - 180
            for frame in frames[start:stop] if valid_angles(frame)
        ]
        span = clocks[stop - 1] - clocks[start]
        usable = len(roll_delta) == 20 and 850_000 <= span <= 1_050_000 and all(
            clocks[index] - clocks[index - 1] <= 75_000 for index in range(start + 1, stop)
        )
        delta = median(roll_delta) if usable else None
        windows.append({
            "first_csv_line": start + 2,
            "last_csv_line": stop + 1,
            "start_s": (clocks[start] - clocks[0]) / 1_000_000,
            "last_frame_s": (clocks[stop - 1] - clocks[0]) / 1_000_000,
            "valid_frames": len(roll_delta),
            "recorded_prompt": " / ".join(dict.fromkeys(labels[start:stop])),
            "median_roll_drop_deg": round(delta, 3) if delta is not None else None,
            "angle_band_assuming_worn": angle_band(delta),
        })
    return reference, summaries, windows


def angle_band(delta):
    if delta is None:
        return "insufficient_data"
    if delta >= 35:
        return "large_roll_drop"
    if delta >= 15:
        return "medium_roll_drop"
    return "below_15_deg"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Directory containing the three source files")
    parser.add_argument("output", type=Path, help="Output directory")
    parser.add_argument("--manifest", type=Path, default=Path(__file__).with_name("recording.json"))
    args = parser.parse_args()
    if args.output.resolve() == args.source.resolve():
        parser.error("Choose an output directory separate from the source")
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        frames, clocks, audit = read_recording(args.source, manifest)
        reference, segments, windows = replay(frames, clocks, manifest)
        report = {
            "recording_id": manifest["recording_id"],
            "source": manifest["source"],
            **audit,
            "prompt_annotations": "Prompt schedule only. Actual action onset and wear state unverified.",
            "wear_reference": {"csv_lines": manifest["anchor_lines"], "roll_rel_deg": reference},
            "exploratory_roll_drop_thresholds_deg": [15, 35],
            "independent_evaluation": None,
            "independent_evaluation_blocker": "One recording and no verified ground-truth labels.",
            "segments": segments,
        }
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "audit.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        with (args.output / "windows.csv").open("w", encoding="utf-8-sig", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=WINDOW_FIELDS)
            writer.writeheader()
            writer.writerows(windows)
        print(f"{audit['serial_exact_rows']} exact serial rows, {len(windows)} replay windows")
    except (OSError, ValueError, KeyError, csv.Error) as error:
        parser.exit(1, f"Replay failed: {error}\n")


if __name__ == "__main__":
    main()
