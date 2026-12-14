"""Render the two prompt-only pause reports as a portable comparison."""

import argparse
import json
from html import escape
from pathlib import Path


def render(report, name):
    duration = report["duration_us"]
    def bars(intervals):
        return "".join(
            f'<i title="{start/1e6:.2f}–{end/1e6:.2f} 秒" style="left:{100*start/duration:.3f}%;'
            f'width:{100*(end-start)/duration:.3f}%"></i>' for start, end in intervals
        )
    rows = "".join(
        "<tr><td>" + escape(row["prompt"]) + "</td>" +
        "".join(f"<td>{row[key]:.2f}</td>" for key in ("original_s", "candidate_s", "unknown_s")) + "</tr>"
        for row in report["prompt_overlap"]
    )
    prompts = "".join(
        f'<li>{item["start_s"]} 秒 · {escape(item["prompt"])}</li>' for item in report["prompts"]
    )
    return f"""<section><h2>{name}</h2>
<p>跨度 {duration/1e6:.2f} 秒，最长原版 {report['original_longest_s']:.2f} 秒，候选 {report['candidate_longest_s']:.2f} 秒。</p>
<p>原版计时</p><div class="track">{bars(report['original_intervals_us'])}</div>
<p>候选计时</p><div class="track candidate">{bars(report['candidate_intervals_us'])}</div>
<p>候选未知</p><div class="track unknown">{bars(report['unknown_us'])}</div>
<p>统一横轴 0–{duration/1e6:.2f} 秒。提示时间如下。</p><ul>{prompts}</ul>
<table><thead><tr><th>计划提示</th><th>原版重叠秒</th><th>候选重叠秒</th><th>候选未知秒</th></tr></thead>
<tbody>{rows}</tbody></table></section>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.resolve() in {args.first.resolve(), args.second.resolve()}:
        parser.error("Output must not replace an input")
    sections = [
        render(json.loads(path.read_text(encoding="utf-8")), name)
        for path, name in ((args.first, "首份 USB 录制"), (args.second, "第二份 BLE 录制"))
    ]
    args.output.write_text("""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>佩戴待确认 · 两份录制对照</title>
<style>body{background:#edf3f7;color:#193447;font:16px/1.6 system-ui,sans-serif}
main{max-width:850px;margin:28px auto;padding:0 14px}section{background:white;padding:16px;margin:16px 0}
.track{position:relative;height:14px;background:#e5edf2}.track i{position:absolute;height:100%;background:#24547a}
.candidate i{background:#006e60}.unknown i{background:#a76b25}
ul{columns:2;padding-left:20px}table{width:100%;border-collapse:collapse}th,td{padding:5px;border-bottom:1px solid #dce5ec;text-align:left}
@media(max-width:490px){ul{columns:1}th,td{font-size:14px}}</style>
<main><h1>佩戴待确认 · 两份录制对照</h1>
<p>内部试验。提示只用于对照，实际动作与佩戴状态仍待人工标注。未知不计时；这也可能漏掉仍在佩戴的极端低头。是否重校准以输入报告对应的试验设置为准。</p>
<p>加速度不可用时，有效角度仍沿用原算法。角度失效或采样中断会暂停。</p>
""" + "".join(sections) + "</main></html>\n", encoding="utf-8")


if __name__ == "__main__":
    main()
