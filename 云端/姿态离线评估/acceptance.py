"""Compare causal capture replay against synchronized human interval labels."""

import argparse
import csv
import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from analysis import MAX_GAP_US, timing
from replay import parse_capture


LABEL_STATES = {"upright", "low_head", "not_worn", "uncertain"}
LABEL_FIELDS = ["start_s", "end_s", "state", "note"]


def read_labels(path, end_us):
    labels = []
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source, strict=True)
        if rows.fieldnames != LABEL_FIELDS:
            raise ValueError("Label columns must be start_s,end_s,state,note")
        for row in rows:
            try:
                times = [Decimal(row[key]) * 1_000_000 for key in ("start_s", "end_s")]
                if any(not t.is_finite() or t != t.to_integral_value() for t in times):
                    raise ValueError("Seconds must be finite with at most six decimal places")
                start, end = map(int, times)
            except (InvalidOperation, TypeError, ValueError) as error:
                raise ValueError(f"Invalid timestamp at label line {rows.line_num}") from error
            if (
                None in row or row["note"] is None or row["state"] not in LABEL_STATES
                or not (0 <= start < end <= end_us)
                or (labels and start < labels[-1]["end"])
            ):
                raise ValueError(f"Invalid, overlapping or out-of-bounds label line {rows.line_num}")
            labels.append({
                "line": rows.line_num, "start": start, "end": end,
                "state": row["state"], "note": row["note"],
            })
    if not labels:
        raise ValueError("No annotation intervals")
    return labels


def intervals(points, ticks):
    runs, supported = [], []
    active = None
    for index, point in enumerate(points):
        tick = ticks[index]
        next_tick = ticks[index + 1] if index + 1 < len(ticks) else None
        contiguous = next_tick is not None and next_tick - tick <= MAX_GAP_US
        if point["state"] != "unknown" and contiguous:
            supported.append((tick, next_tick))
        if point["state"] != "observed":
            continue
        if active is None:
            active = {
                "confirmed": tick, "start": tick - round(point["continuous"] * 1_000_000),
            }
        next_state = points[index + 1]["state"] if contiguous else "unknown"
        if next_state != "observed":
            stopped = next_state != "unknown"
            runs.append({
                **active, "end": next_tick if contiguous else tick, "stop_observed": stopped,
            })
            active = None
    return runs, supported


def overlap(a, b, c, d):
    return max(0, min(b, d) - max(a, c))


def assess(labels, runs, supported):
    expected = [label for label in labels if label["state"] == "low_head"]
    pairs = sorted((
        (overlap(label["start"], label["end"], run["start"], run["end"]), i, j)
        for i, label in enumerate(expected) for j, run in enumerate(runs)
    ), key=lambda item: (-item[0], item[1], item[2]))
    matched, used = {}, set()
    for common, i, j in pairs:
        if common and i not in matched and j not in used:
            matched[i] = j
            used.add(j)

    deviations = []
    for index, label in enumerate(expected):
        row = {
            "label_line": label["line"],
            "expected_start_s": label["start"] / 1_000_000,
            "expected_end_s": label["end"] / 1_000_000,
        }
        if index not in matched:
            row["status"] = "missed"
        else:
            run = runs[matched[index]]
            row.update({
                "status": "matched",
                "detected_episode": matched[index] + 1,
                "candidate_start_error_s": (run["start"] - label["start"]) / 1_000_000,
                "confirmation_error_s": (run["confirmed"] - label["start"]) / 1_000_000,
                "stop_error_s": (run["end"] - label["end"]) / 1_000_000 if run["stop_observed"] else None,
            })
        deviations.append(row)

    not_worn = [label for label in labels if label["state"] == "not_worn"]
    nonwear_metrics = None
    if not_worn:
        def intersect(start, end):
            return sum(overlap(label["start"], label["end"], start, end) for label in not_worn)

        nonwear_metrics = {
            "labeled_s": sum(label["end"] - label["start"] for label in not_worn) / 1_000_000,
            "analyzable_s": sum(intersect(start, end) for start, end in supported) / 1_000_000,
            "false_counted_s": sum(intersect(run["start"], run["end"]) for run in runs) / 1_000_000,
            "false_counted_after_confirmation_s": sum(
                intersect(run["confirmed"], run["end"]) for run in runs
            ) / 1_000_000,
        }
    return {
        "low_head_labels": deviations,
        "unmatched_detected_episodes": [index + 1 for index in range(len(runs)) if index not in used],
        "detected_episodes": [
            {
                "start_s": run["start"] / 1_000_000,
                "confirmed_at_s": run["confirmed"] / 1_000_000,
                "end_s": run["end"] / 1_000_000,
                "stop_observed": run["stop_observed"],
            } for run in runs
        ],
        "nonwear": nonwear_metrics,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("labels", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--anchor-lines", required=True, nargs=2, type=int, metavar=("FIRST", "LAST"))
    parser.add_argument("--label-source", required=True, choices=("synchronized_manual", "fixture"))
    args = parser.parse_args()
    if args.output.resolve() in {args.capture.resolve(), args.labels.resolve()}:
        parser.error("Output must be separate from both inputs")

    try:
        content = args.capture.read_bytes()
        _, frames, clocks, _ = parse_capture(content)
        ticks = [ts - clocks[0] for ts in clocks]
        labels = read_labels(args.labels, ticks[-1])
        result = timing(frames, clocks, args.anchor_lines)
        if result["anchor_roll_deg"] is None:
            raise ValueError("Wear reference contains invalid angles")
        runs, supported = intervals(result["points"], ticks)
        report = {
            "label_source": args.label_source,
            "scope": "mechanics_only" if args.label_source == "fixture" else "one_labeled_capture",
            "capture_sha256": hashlib.sha256(content).hexdigest(),
            "labels_sha256": hashlib.sha256(args.labels.read_bytes()).hexdigest(),
            "anchor_csv_lines": args.anchor_lines,
            "anchor_roll_deg": result["anchor_roll_deg"],
            "frames": len(frames),
            "elapsed_s": ticks[-1] / 1_000_000,
            **assess(labels, runs, supported),
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"{len(frames)} frames; annotation source: {args.label_source}")
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(1, f"Acceptance failed: {error}\n")


if __name__ == "__main__":
    main()
