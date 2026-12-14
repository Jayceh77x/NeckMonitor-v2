"""Simulate fixed frame delays on the same archive without changing baseline defaults."""

import argparse
import json
from pathlib import Path

from acceptance import intervals, overlap
from ble_archive import analyze_archive
from replay import parse_capture
from wear_pause import pause_replay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.archive.resolve() == args.output.resolve():
        parser.error("Output must be separate from the archive")
    archive = analyze_archive(args.archive, [42, 121], include_csv=True)
    _, frames, clocks, _ = parse_capture(archive["_csv"])
    ticks = [ts - clocks[0] for ts in clocks]
    hand, = [row for row in archive["prompts"] if "手持" in row["prompt"]]
    start, end = (row * 1_000_000 for row in (hand["start_s"], hand["end_s"]))
    result = []
    for delay in (0, 1, 2, 4):
        points, pauses = pause_replay(frames, clocks, [[42, 121]], experimental_delay_frames=delay)
        runs, _ = intervals(points, ticks)
        matched = [r for r in runs if overlap(start, end, r["start"], r["end"])]
        observed = [p for p in points if hand["start_s"] <= p["t"] < hand["end_s"] and p["state"] == "observed"]
        result.append({
            "simulated_delay_frames": delay, "pauses": pauses,
            "confirmed_in_prompt": bool(observed), "confirmed_frames_in_prompt": len(observed),
            "first_confirmation_s": observed[0]["t"] if observed else None,
            "peak_displayed_accumulation_s": max((p["continuous"] for p in observed), default=0),
            "qualified_overlap_s": sum(overlap(start, end, r["start"], r["end"]) for r in matched) / 1e6,
            "post_confirmation_overlap_s": sum(overlap(start, end, r["confirmed"], r["end"]) for r in matched) / 1e6,
        })
    args.output.write_text(json.dumps({
        "scope": "simulated_latency_prompt_only", "source_sha256": archive["csv_sha256"],
        "prompt_window_s": [start / 1e6, end / 1e6], "results": result,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
