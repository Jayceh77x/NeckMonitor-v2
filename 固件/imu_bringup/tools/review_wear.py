"""Verify downloaded NM1 sessions and summarize prompt windows locally."""
import argparse
from bisect import bisect_left
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

from wireless_capture import ROW, Status, check_record, csv_line
from capture_sequence import CSV_HEADER


def wrap(angle):
    return (angle + 180) % 360 - 180


def review(folder):
    meta = json.loads((folder / "verified.json").read_text(encoding="utf-8"))
    info = Status(**{k: meta[k] for k in Status.__annotations__})
    raw = (folder / "samples.bin").read_bytes()
    stamps = check_record(info, raw)
    if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        raise ValueError("原始文件 SHA256 不符")
    samples = list(ROW.iter_unpack(raw))
    lines = (folder / "连续动作.csv").read_text(encoding="ascii").splitlines()
    if lines != [CSV_HEADER] + [csv_line(row) for row in samples]:
        raise ValueError("CSV 与原始记录不一致")
    events = meta["events"]
    cues = events.get("cues", [])
    if not cues or not stamps or events.get("rid") != info.rid:
        raise ValueError("缺少本轮实际提示时刻，不能按计划推算")
    seconds = [(stamp - info.start_us) / 1e6 for stamp in stamps]
    guide_stop = events.get("guide_stop")
    if guide_stop is None:
        guide_stop = 150
    reference = None
    for i, (start, name) in enumerate(cues):
        end = cues[i+1][0] if i+1 < len(cues) else guide_stop
        if not 0 <= start < end <= 150:
            raise ValueError("提示时刻异常")
        # Keep the original inclusive CSV bounds. For comparison only, trim
        # 2 s after each prompt and 1 s before the next, rejecting bad frames.
        a, b = bisect_left(seconds, start), bisect_left(seconds, end)
        lo, hi = bisect_left(seconds, start+2), bisect_left(seconds, end-1)
        rows = [r for r in samples[lo:hi] if r[7] and r[8]]
        if not i and rows:
            anchor = rows[0][14]
            reference = anchor + median(wrap(r[14] - anchor) for r in rows)
        forward = [wrap(reference-r[14]) for r in rows] if reference is not None else []
        flags = []
        if info.state != "saved" or info.drops:
            flags.append("全段需检查")
        if (a == b or seconds[a]-start > .075 or end-seconds[b-1] > .075 or
                any(stamps[j] - stamps[j-1] > 75000 for j in range(max(a, 1), b))):
            flags.append("缺帧或超时")
        if not rows or len(rows) < hi-lo:
            flags.append("缺有效角度")
        if not forward:
            flags.append("无法比较")
        yield [info.rid, events["plan"], name, start, end, a+2 if a < b else "",
               b+1 if a < b else "", len(rows), round(median(forward), 2) if forward else "",
               "、".join(flags) or "通过", "仅提示，待核实"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = [row for folder in args.folders for row in review(folder)]
    with args.out.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["记录号", "方案", "提示动作", "显示秒", "结束秒_不含", "CSV首行", "CSV末行",
                         "掐头2秒去尾1秒后有效帧", "相对本轮起始前倾中位数_度", "采样检查", "标注性质"])
        writer.writerows(rows)


if __name__ == "__main__":
    main()
