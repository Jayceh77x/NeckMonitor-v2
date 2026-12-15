"""Local-only session comparison and held-out sensitivity replay."""
import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
from statistics import fmean, pstdev

from acceptance import assess, intervals, overlap, read_labels
from analysis import ADVICE, timing
from app.services.deepseek_advice import choose_advice
from ble_archive import analyze_archive
from replay import parse_capture, read_recording
from wear_pause import motion_review_intervals, pause_replay

AXES = [f"{axis}_raw" for axis in "ax ay az gx gy gz".split()]
ANCHOR = [42, 121]
VERSION = 2
REVIEW_MARKS = {
    "check_wear": "wear_uncertain",
    "check_reference": "check_calibration",
    "take_break": "review_posture",
}


def load(path, anchor, member_root=None):
    if path.is_dir():
        manifest = json.loads(Path(__file__).with_name("recording.json").read_text(encoding="utf-8"))
        _, _, audit = read_recording(path, manifest)
        data = (path / "连续动作.csv").read_bytes()
        proof = {"serial_exact_rows": audit["serial_exact_rows"]}
    elif path.suffix.lower() == ".zip":
        archive = analyze_archive(path, anchor, include_csv=True, member_root=member_root)
        data = archive.pop("_csv")
        proof = {key: archive[key] for key in ("binary_csv_matches", "binary_crc", "prompts")}
    else:
        data = path.read_bytes()
        proof = {"source": "standalone_csv_schema_verified"}
    _, frames, clocks, _ = parse_capture(data)
    return hashlib.sha256(data).hexdigest(), frames, [ts - clocks[0] for ts in clocks], proof


def features(frames, ticks, original, candidate):
    start = 0
    while start < len(frames):
        bucket = ticks[start] // 1_000_000
        end = start + 1
        while end < len(frames) and ticks[end] // 1_000_000 == bucket:
            end += 1
        stats = {}
        for axis in AXES:
            values = [frame[axis] for frame in frames[start:end] if math.isfinite(frame[axis])]
            stats[axis] = {"finite": len(values), "mean": fmean(values) if values else None,
                           "sd": pstdev(values) if values else None}
        yield {"first_csv_line": start + 2, "last_csv_line": end + 1,
               "start_us": ticks[start], "last_frame_us": ticks[end - 1], "axes": stats,
               "A_states": sorted({p["state"] for p in original[start:end]}),
               "B_states": sorted({p["state"] for p in candidate[start:end]})}
        start = end


def summarize(points, ticks, labels):
    runs, supported = intervals(points, ticks)
    unknown = []
    cursor = 0
    for first, last in supported:
        if cursor < first:
            unknown.append((cursor, first))
        cursor = last
    if cursor < ticks[-1]:
        unknown.append((cursor, ticks[-1]))
    result = {"episodes_us": runs, "unknown_intervals_us": unknown,
              "counted_s": sum(run["end"] - run["start"] for run in runs) / 1e6,
              "unknown_s": (ticks[-1] - sum(b - a for a, b in supported)) / 1e6}
    if labels:
        result["metrics"] = assess(labels, runs, supported)
        for key, states in (("overcount_s", {"upright", "not_worn"}), ("missed_low_head_s", {"low_head"})):
            duration = 0
            for label in labels:
                if label["state"] in states:
                    length = label["end"] - label["start"]
                    counted = sum(overlap(label["start"], label["end"], run["start"], run["end"]) for run in runs)
                    duration += length - counted if key == "missed_low_head_s" else counted
            result["metrics"][key] = duration / 1e6
    return result


def review_scope(summary, signature, cache, mode, approve=None):
    model = os.environ.get("OFFLINE_REVIEW_MODEL", "deepseek-flash") if mode == "deepseek" else "fixture"
    key = hashlib.sha256(json.dumps([VERSION, signature, model, summary], sort_keys=True).encode()).hexdigest()
    result = {"fingerprint": key, "outbound_candidate": summary, "status": "disabled_offline"}
    if mode == "disabled_offline":
        return result
    if mode == "deepseek" and approve != key:
        return {**result, "status": "awaiting_exact_approval"}

    status = "deepseek" if mode == "deepseek" else "mock_structured"
    cached = cache.get(key)
    if isinstance(cached, dict) and cached.get("status") == status and cached.get("action") in ADVICE:
        return {**result, **cached, "text": ADVICE[cached["action"]], "cache_hit": True}

    def responder(request, timeout):
        action = "check_wear" if summary["B_unknown_s"] else "take_break"
        return io.BytesIO(json.dumps({"choices": [{"message": {
            "content": json.dumps({"action": action})}}]}).encode())

    if mode == "mock_structured":
        reply = choose_advice(summary, ADVICE, key="fixture", open_response=responder)
    else:
        reply = choose_advice(summary, ADVICE, key=os.environ.get("OFFLINE_REVIEW_KEY", "").strip(), model=model)
    if reply.get("status") != "deepseek":
        return {**result, **reply}
    action = next(action for action, text in ADVICE.items() if text == reply["text"])
    cache[key] = {"status": status, "action": action}
    return {**result, **cache[key], "text": reply["text"], "cache_hit": False}


def review_tracks(original, candidate, end_us, signature, cache, mode, approve):
    ranges = [("session", 0, end_us)]
    ranges.extend(("anomaly", run["start"], run["end"]) for run in original["episodes_us"] if run["start"] < run["end"])
    result = []
    for scope, start, end in ranges:
        totals = {}
        for name, track in (("A", original), ("B", candidate)):
            totals[name] = sum(overlap(start, end, run["start"], run["end"]) for run in track["episodes_us"]) / 1e6
        unknown = sum(overlap(start, end, first, last) for first, last in candidate["unknown_intervals_us"]) / 1e6
        summary = {"scope": scope, "duration_s": (end - start) / 1e6, "A_counted_s": totals["A"],
                   "B_counted_s": totals["B"], "B_unknown_s": unknown}
        review = review_scope(summary, [signature, start, end], cache, mode, approve)
        result.append({"scope": scope, "start_us": start, "end_us": end, **review})
    annotations = []
    for window in result[1:]:
        summary = window["outbound_candidate"]
        delta = round(summary["A_counted_s"] - summary["B_counted_s"], 6)
        annotations.append({
            "start_us": window["start_us"], "end_us": window["end_us"],
            "rule_mark": "timing_difference" if delta else "timing_agrees",
            "A_minus_B_s": delta,
            "review_mark": REVIEW_MARKS.get(window.get("action")),
            "review_status": window["status"],
        })
    mark_stats = {}
    for mark in REVIEW_MARKS.values():
        marked = [annotation for annotation in annotations if annotation["review_mark"] == mark]
        mark_stats[mark] = {
            "count": len(marked),
            "window_s": sum(entry["end_us"] - entry["start_us"] for entry in marked) / 1e6,
            "timing_difference_s": round(sum(abs(entry["A_minus_B_s"]) for entry in marked), 6),
        }
    return {**result[0], "timing_track": "B", "anomaly_reviews": result[1:],
            "annotations": annotations, "mark_stats": mark_stats,
            "disputed_windows": sum(bool(entry["A_minus_B_s"]) for entry in annotations)}


def run(sessions, cache, mode, approve=None, motion_shadow=False):
    results, traces, sensitivities, seen = [], [], [], set()
    group_partitions = {}
    for path, anchor, label_path, partition, member_root, recording_group in sessions:
        sha, frames, ticks, proof = load(path, anchor, member_root)
        recording_group = recording_group or sha
        previous_partition = group_partitions.get(recording_group)
        if previous_partition is not None and previous_partition != partition and (
            previous_partition in {"train", "verify"} or partition in {"train", "verify"}
        ):
            raise ValueError("Recording group cannot cross train/verify partitions")
        group_partitions[recording_group] = partition
        sample_signature = hashlib.sha256(json.dumps(
            [ticks, [[frame[column] for column in AXES] for frame in frames]],
            separators=(",", ":"),
        ).encode()).hexdigest()
        if sample_signature in seen:
            raise ValueError("Duplicate recording across sessions")
        seen.add(sample_signature)
        labels = read_labels(label_path, ticks[-1]) if label_path else None
        if labels and all(label["state"] == "uncertain" for label in labels):
            labels = None
        original = timing(frames, ticks, anchor)
        candidate, pauses = pause_replay(frames, ticks, [anchor])
        a = summarize(original["points"], ticks, labels)
        b = summarize(candidate, ticks, labels)
        c = review_tracks(a, b, ticks[-1], [sha, anchor], cache, mode, approve)
        results.append({"sha256": sha, "recording_group": recording_group,
                        "frames": len(frames), "partition": partition, "anchor": anchor,
                        "duration_s": ticks[-1] / 1e6, "proof": proof,
                        "labels": "provided" if labels else "missing",
                        "A": a, "B": b, "C": c, "pauses": pauses})
        traces.append({"sha256": sha, "A": original["points"], "B": candidate, "C": c["annotations"],
                       "windows": list(features(frames, ticks, original["points"], candidate))})
        if motion_shadow:
            marks = motion_review_intervals(frames, ticks)
            def marked_counted(start, end):
                return sum(overlap(max(start, first), min(end, last), episode["start"], episode["end"])
                           for first, last in marks for episode in b["episodes_us"]) / 1e6

            results[-1]["D_motion_shadow"] = {
                "time_track": "B",
                "marked_s": sum(last - first for first, last in marks) / 1e6,
                "marked_B_counted_s": marked_counted(0, ticks[-1]),
                "prompt_overlap": [
                    {"prompt": prompt["prompt"],
                     "marked_B_counted_s": marked_counted(round(prompt["start_s"] * 1e6),
                                                         round(prompt["end_s"] * 1e6))}
                    for prompt in proof.get("prompts", [])
                ],
            }
            traces[-1]["D_motion_shadow"] = [
                {"start_us": first, "end_us": last, "review_mark": "strong_rotation"}
                for first, last in marks
            ]
        candidates = []
        for delay in (0, 1, 2, 4):
            points, _ = pause_replay(frames, ticks, [anchor], experimental_delay_frames=delay)
            candidates.append(summarize(points, ticks, labels))
        sensitivities.append(candidates)

    training = [i for i, r in enumerate(results) if r["partition"] == "train" and r["labels"] == "provided"]
    validation = [i for i, r in enumerate(results) if r["partition"] == "verify"]
    def score(index):
        metrics = [sensitivities[i][index]["metrics"] for i in training]
        return sum(m["overcount_s"] + m["missed_low_head_s"] for m in metrics)

    best = min(range(4), key=score) if training else None
    settings = (0, 1, 2, 4)
    personalization = {"selected_delay_frames": settings[best] if best is not None else None,
                        "train_sha256": [results[i]["sha256"] for i in training],
                        "verify_sha256": [results[i]["sha256"] for i in validation],
                        "training_candidates": [
                            {"delay_frames": d, "labeled_error_s": score(j) if training else None,
                             "replay": [{"sha256": r["sha256"], "counted_s": sensitivities[i][j]["counted_s"],
                                         "unknown_s": sensitivities[i][j]["unknown_s"]}
                                        for i, r in enumerate(results) if r["partition"] == "train"]}
                            for j, d in enumerate(settings)],
                        "held_out": [{"sha256": results[i]["sha256"], "baseline": sensitivities[i][0],
                                      "selected": sensitivities[i][best]} for i in validation] if best is not None else [],
                        "validation_status": (
                            "no_selected_candidate" if best is None else
                            "labeled_heldout_available" if any(results[i]["labels"] == "provided" for i in validation)
                            else "heldout_labels_missing"),
                        "deployed": False}
    return {"sessions": results, "personalization": personalization}, traces


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output_dir", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--mock", action="store_true", help="Inject a synthetic model response. No network.")
    modes.add_argument("--deepseek", action="store_true", help="Preview the exact aggregate before authorized submission.")
    parser.add_argument("--motion-shadow", action="store_true", help="Add offline strong-rotation review markers without changing posture time.")
    parser.add_argument("--approve-summary", help="Approve one fingerprint produced by --deepseek preview.")
    args = parser.parse_args()
    source = args.manifest.resolve()
    output = args.output_dir.resolve()
    entries = json.loads(source.read_text(encoding="utf-8-sig"))
    sessions = []
    mode = "mock_structured" if args.mock else "deepseek" if args.deepseek else "disabled_offline"
    if args.approve_summary and not args.deepseek:
        parser.error("--approve-summary requires --deepseek")
    if args.mock and any(entry.get("source_kind") != "synthetic_fixture" for entry in entries):
        parser.error("--mock requires every source_kind to be synthetic_fixture")
    for entry in entries:
        path = (source.parent / entry["source"]).resolve()
        labels = (source.parent / entry["labels"]).resolve() if entry.get("labels") else None
        partition = entry.get("partition", "unassigned")
        if partition not in {"train", "verify", "unassigned"}:
            parser.error("partition must be train, verify, or unassigned")
        sessions.append((
            path, entry.get("anchor_lines", ANCHOR), labels, partition,
            entry.get("member_root"), entry.get("recording_group"),
        ))
    outputs = [output / name for name in ("report.json", "timeline.json", "model-cache.json")]
    if not sessions or any(p in outputs for p in [source, *(p for path, _, labels, *_ in sessions for p in (path, labels))]):
        parser.error("At least one session is required; outputs cannot overlap inputs")
    cache = {"mode": mode, "entries": {}}
    if outputs[2].exists():
        stored = json.loads(outputs[2].read_text(encoding="utf-8"))
        if stored.get("mode") != mode or not isinstance(stored.get("entries"), dict):
            parser.error("Model cache mode differs; use a separate output directory")
        if mode != "disabled_offline":
            cache = stored
    report, timeline = run(sessions, cache["entries"], mode, args.approve_summary, args.motion_shadow)
    report["model_mode"] = mode
    if args.approve_summary and not any(
        review["fingerprint"] == args.approve_summary
        for session in report["sessions"]
        for review in [session["C"], *session["C"]["anomaly_reviews"]]
    ):
        parser.error("Approved fingerprint does not match these inputs and model")
    output.mkdir(parents=True, exist_ok=True)
    for path, payload in zip(outputs, (report, timeline, cache), strict=True):
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        temporary.replace(path)


if __name__ == "__main__":
    main()
