"""Experimental causal pause gate. Uncertainty is not confirmed removal."""

import argparse
import hashlib
import json
from math import isfinite, sqrt
from pathlib import Path
from statistics import median

from acceptance import intervals, overlap
from analysis import MAX_GAP_US, timing
from ble_archive import analyze_archive
from replay import parse_capture, valid_angles

AXES = ("ax_raw", "ay_raw", "az_raw")


def unit(values):
    magnitude = sqrt(sum(value * value for value in values))
    return [value / magnitude for value in values] if magnitude and isfinite(magnitude) else None


def similarity(first, second):
    return sum(a * b for a, b in zip(first, second))


def pause_replay(frames, clocks, anchors, *, experimental_delay_frames=0):
    if experimental_delay_frames < 0:
        raise ValueError("Experimental delay cannot be negative")
    spans = [(a - 2, b - 2) for a, b in anchors]
    if any(a < 0 or a > b for a, b in spans) or any(
        a <= prev for (_, prev), (a, _) in zip(spans, spans[1:])
    ):
        raise ValueError("Invalid or overlapping calibration spans")
    output = [{"t": (ts - clocks[0]) / 1e6, "state": "unknown", "continuous": None,
               "drop": None, "observation_line_met": False} for ts in clocks]
    pauses = []
    for index, (first, last) in enumerate(spans):
        if last >= len(frames):
            continue
        reference = frames[first:last + 1]
        vectors = [unit([f[axis] for axis in AXES]) for f in reference if f["acc_usable"] == 1]
        contiguous = all(clocks[row] - clocks[row - 1] <= MAX_GAP_US for row in range(first + 1, last + 1))
        usable = contiguous and all(map(valid_angles, reference)) and len(vectors) >= .8 * len(reference) and all(vectors)
        gravity = unit([median(v[axis] for v in vectors) for axis in range(3)]) if usable else None
        if gravity is None or any(similarity(v, gravity) < .94 for v in vectors):
            pauses.append({"csv_line": last + 2, "reason": "reference_not_stable_or_usable"})
            continue
        roll = median(f["roll_rel_deg"] for f in reference)
        limit = min(len(frames), spans[index + 1][0]) if index + 1 < len(spans) else len(frames)
        for row in range(last + 1, limit):
            frame = frames[row]
            cause = None
            if not valid_angles(frame) or clocks[row] - clocks[row - 1] > MAX_GAP_US:
                cause = "angle_or_sample_gap"
            elif frame["acc_usable"] == 1 and abs((roll - frame["roll_rel_deg"] + 180) % 360 - 180) >= 75:
                current = unit([frame[axis] for axis in AXES])
                if current and similarity(current, gravity) <= .5:
                    cause = "extreme_roll_and_gravity_change"
            if cause:
                delay = experimental_delay_frames if cause == "extreme_roll_and_gravity_change" else 0
                cutoff = min(row + delay, limit)
                if cutoff < limit:
                    pauses.append({"csv_line": cutoff + 2, "time_s": output[cutoff]["t"], "reason": cause})
                limit = cutoff
                break
        timed = timing(frames[first:limit], clocks[first:limit], [2, last - first + 2])
        for row, point in enumerate(timed["points"], first):
            output[row] = {**point, "t": output[row]["t"]}
    return output, pauses



def motion_review_intervals(frames, clocks):
    """Mark strong rotation for review while retaining all posture timing."""
    axes = ("gx_dps", "gy_dps", "gz_dps")
    sustained_start = quiet_start = active = None
    marks = []
    for index, (frame, clock) in enumerate(zip(frames, clocks, strict=True)):
        speed = [frame[axis] for axis in axes]
        valid = all(map(isfinite, speed))
        gap = index and clock - clocks[index - 1] > MAX_GAP_US
        if gap or not valid:
            if active is not None:
                marks.append((active, clocks[index - 1]))
            sustained_start = quiet_start = active = None
            continue
        moving = sum(value * value for value in speed) >= 45 ** 2
        if moving:
            quiet_start = None
            if sustained_start is None:
                sustained_start = clock
            if active is None and clock - sustained_start >= 150_000:
                active = clock
        else:
            sustained_start = None
            if quiet_start is None:
                quiet_start = clock
            if active is not None and clock - quiet_start >= 250_000:
                marks.append((active, clock))
                active = None
    if active is not None:
        marks.append((active, clocks[-1]))
    return marks


def compare(frames, clocks, anchors, prompts):
    original = timing(frames, clocks, anchors[0])["points"]
    candidate, pauses = pause_replay(frames, clocks, anchors)
    ticks = [clock - clocks[0] for clock in clocks]
    orig_runs, _ = intervals(original, ticks)
    new_runs, supported = intervals(candidate, ticks)
    table = []
    for prompt in prompts:
        start, end = (round(prompt[k] * 1e6) for k in ("start_s", "end_s"))
        end = min(end, ticks[-1])
        def counted(runs):
            return sum(overlap(start, end, run["start"], run["end"]) for run in runs) / 1e6
        table.append({
            "prompt": prompt["prompt"], "original_s": counted(orig_runs), "candidate_s": counted(new_runs),
            "unknown_s": (end - start - sum(overlap(start, end, a, b) for a, b in supported)) / 1e6,
        })
    maxima = [round(max(p["continuous"] or 0 for p in series), 6) for series in (original, candidate)]
    unknown = []
    cursor = 0
    for start, end in supported:
        if cursor < start:
            unknown.append([cursor, start])
        cursor = end
    if cursor < ticks[-1]:
        unknown.append([cursor, ticks[-1]])
    return {"comparison": "prompt_schedule_only", "pauses": pauses, "original_longest_s": maxima[0],
            "candidate_longest_s": maxima[1], "prompt_overlap": table, "duration_us": ticks[-1],
            "original_intervals_us": [[run["start"], run["end"]] for run in orig_runs],
            "candidate_intervals_us": [[run["start"], run["end"]] for run in new_runs], "unknown_us": unknown,
            "prompts": prompts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--recalibrate", nargs=2, type=int, action="append", default=[])
    args = parser.parse_args()
    if args.data.resolve() == args.output.resolve():
        parser.error("Output must not replace the input")
    if args.data.suffix.lower() == ".zip":
        archive = analyze_archive(args.data, [42, 121], include_csv=True)
        data, prompts = archive.pop("_csv"), archive["prompts"]
    else:
        data = args.data.read_bytes()
        manifest = json.loads(Path(__file__).with_name("recording.json").read_text(encoding="utf-8"))
        if hashlib.sha256(data).hexdigest() != manifest["sha256"]["连续动作.csv"]:
            parser.error("CSV must match the first recording manifest; use ZIP for BLE captures")
        prompts = [{"prompt": row["prompt"], "start_s": index * 8, "end_s": (index + 1) * 8}
                   for index, row in enumerate(manifest["segments"])]
    _, frames, clocks, _ = parse_capture(data)
    result = compare(frames, clocks, [[42, 121], *args.recalibrate], prompts)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
