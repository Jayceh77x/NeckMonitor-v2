"""Second NeckMonitor wear recording with a shared clock for cues and observed events."""

import argparse
from datetime import datetime, timedelta, timezone
import time
import tkinter as tk
from tkinter import ttk

from capture_sequence import Recorder, build_report
from capture_pose import select_port


BEIJING = timezone(timedelta(hours=8), "北京时间")
PHASES = (
    (0, "自然平视"),
    (10, "轻微低头"),
    (25, "第一次恢复平视"),
    (40, "明显低头"),
    (55, "第二次恢复平视"),
    (70, "左右转头后回正"),
    (90, "走几步再停稳"),
    (110, "摘下装置并手持"),
    (120, "放到桌上并放稳"),
    (135, "重新戴回，平视"),
)
DURATION = 150


class WearRepeat(Recorder):
    def __init__(self, window, port_name, device_code):
        super().__init__(window, port_name)
        self.device_code = device_code
        self.cue_pending = None
        self.observed_pending = []
        self.observed = []
        self.capture_time = None
        self.capture_orientation = ""
        self.observation_kind = ""
        window.title("NeckMonitor 第二次佩戴采集")
        window.geometry("720x580")
        for child in window.winfo_children():
            if isinstance(child, ttk.Label) and child.cget("text") == "NeckMonitor 连续动作采集":
                child.config(text="NeckMonitor 第二次佩戴采集")
            elif isinstance(child, ttk.Label) and child.cget("text").startswith("可先把装置"):
                child.config(text="先放稳等校准，再重新戴上并平视。动作自然舒适，走动时保持 USB 线松弛。")
        self.action.config(text="开始 150 秒录制")
        form = ttk.Frame(window)
        form.pack(pady=(15, 5))
        ttk.Label(form, text="佩戴方向").grid(row=0, column=0, sticky="w")
        self.orientation = ttk.Entry(form, width=52)
        self.orientation.grid(row=0, column=1, padx=8)
        ttk.Label(form, text="记下佩戴位置、USB 口朝向和传感器面朝向").grid(row=1, column=1, sticky="w")
        ttk.Label(form, text="标记来源").grid(row=2, column=0, pady=5, sticky="w")
        self.observation = tk.StringVar(value="本人估计（约）")
        ttk.Combobox(
            form, state="readonly", textvariable=self.observation,
            values=("旁人现场观察", "本人估计（约）"), width=22,
        ).grid(row=2, column=1, sticky="w", padx=8)
        self.clock = tk.StringVar(value="开始按钮与动作标记共用一个计时起点")
        ttk.Label(window, textvariable=self.clock).pack(pady=(5, 8))
        controls = ttk.Frame(window)
        controls.pack()
        self.target = tk.StringVar(value=PHASES[0][1])
        ttk.Combobox(
            controls, state="readonly", textvariable=self.target,
            values=tuple(name for _, name in PHASES), width=20,
        ).grid(row=0, column=0, padx=5)
        self.start_marker = ttk.Button(controls, text="记录实际开始（A）", state="disabled", command=lambda: self.mark("开始"))
        self.start_marker.grid(row=0, column=1, padx=5)
        self.reach_marker = ttk.Button(controls, text="记录到位或放稳（B）", state="disabled", command=lambda: self.mark("到位或放稳"))
        self.reach_marker.grid(row=0, column=2, padx=5)
        ttk.Label(
            window,
            text="旁人可跟随提示，分别在实际开始与到位时按 A、B。动作跨过提示边界时，先选对应动作。",
        ).pack(pady=10)
        self.marker_status = tk.StringVar()
        ttk.Label(window, textvariable=self.marker_status).pack()
        window.bind("<KeyPress-a>", lambda event: self.mark_key(event, "开始"))
        window.bind("<KeyPress-b>", lambda event: self.mark_key(event, "到位或放稳"))

    def start(self, allow_uncalibrated=False):
        if not self.port.is_open or (not self.ready and not allow_uncalibrated):
            return
        self.capture_orientation = self.orientation.get().strip() or "待现场确认"
        self.observation_kind = self.observation.get()
        self.orientation.config(state="disabled")
        super().start(allow_uncalibrated)
        self.start_marker.config(state="normal")
        self.reach_marker.config(state="normal")

    def update_cue(self, now):
        elapsed = now - self.started_at
        if elapsed >= DURATION:
            self.finish(True)
            return
        index = max(i for i, (start, _) in enumerate(PHASES) if elapsed >= start)
        boundary = PHASES[index + 1][0] if index + 1 < len(PHASES) else DURATION
        self.clock.set(f"已录 {int(elapsed)} 秒 / {DURATION} 秒 · 下一提示在 {boundary} 秒")
        if index != self.stage_index:
            self.stage_index = index
            name = PHASES[index][1]
            self.cue_pending = name
            self.target.set(name)
            self.status.set(name)
            self.window.bell()

    def mark_key(self, event, kind):
        if event.widget != self.orientation:
            self.mark(kind)

    def mark(self, kind):
        if self.started_at is None or self.finished:
            return
        elapsed = time.monotonic() - self.started_at
        name = self.target.get()
        self.observed_pending.append((name, kind, elapsed))
        self.marker_status.set(f"已标记：{name} · {kind} · {elapsed:.1f} 秒")

    def read_line(self, line):
        previous_count = len(self.samples)
        super().read_line(line)
        if len(self.samples) == previous_count:
            return
        uptime, _ = self.samples[-1]
        if self.capture_time is None:
            self.capture_time = datetime.now(BEIJING)
        if self.cue_pending is not None:
            self.stages.append((self.cue_pending, uptime))
            self.cue_pending = None
        self.observed.extend(
            (name, kind, elapsed, uptime, len(self.samples) + 1)
            for name, kind, elapsed in self.observed_pending
        )
        self.observed_pending.clear()

    def finish(self, completed):
        if self.finished:
            return
        super().finish(completed)
        self.start_marker.config(state="disabled")
        self.reach_marker.config(state="disabled")
        if len(self.samples) < 2:
            return
        times = [uptime for uptime, _ in self.samples]
        angle_rows = sum(line.split(",")[8] == "1" for _, line in self.samples)
        report = build_report(times, [], self.faults, self.firmware_banner, completed and len(self.stages) == len(PHASES), angle_rows)
        metadata = (
            f"设备代号：{self.device_code}\n"
            f"固件版本：{self.firmware_banner.split()[0] if self.firmware_banner else '未捕获启动信息，请核对烧录版本'}\n"
            f"录制起始北京时间（主机收到首帧）：{self.capture_time.isoformat(timespec='milliseconds')}\n"
            f"佩戴方向：{self.capture_orientation}\n"
            f"标记模式：{self.observation_kind}\n"
            "此份为重新佩戴后的第二次连续录制。动作边界另见动作时间表。\n\n"
        )
        (self.folder / "采集说明.txt").write_text(metadata + report, encoding="utf-8")
        self.write_timeline(times)

    def write_timeline(self, times):
        baseline = times[0]
        positions = {uptime: index + 2 for index, uptime in enumerate(times)}
        lines = [
            "第二次重新佩戴连续采集",
            "时间以 CSV 首帧为 0 秒。CSV 第 1 行是表头，所有行号包含首尾。",
            "动作提示区间含过渡。现场标记使用同一录制时钟，CSV 行号对应标记后的第一帧。",
            "",
            "动作提示区间（约）",
        ]
        starts = [(name, positions[uptime]) for name, uptime in self.stages]
        for (name, first), (_, following) in zip(starts, starts[1:] + [("", len(times) + 2)]):
            last = following - 1
            lines.append(f"{name}\t约 {(times[first-2]-baseline)/1e6:.2f}–{(times[last-2]-baseline)/1e6:.2f} s\tCSV {first}–{last} 行")
        lines += ["", f"实际动作标记 · {self.observation_kind}"]
        if not self.observed:
            lines.append("现场未提交实际动作标记。请按上方的约略提示区间回看。")
        for name, kind, _, stamp, row in self.observed:
            approx = "约 " if "约" in self.observation_kind else ""
            lines.append(f"{name}\t{kind}\t{approx}{(stamp-baseline)/1e6:.0f} s\tCSV 第 {row} 行")
        for name, kind, elapsed in self.observed_pending:
            lines.append(f"{name}\t{kind}\t约 {elapsed:.0f} s\t录制结束前未收到后续帧")
        (self.folder / "动作时间表.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port")
    parser.add_argument("--device-code", default="neck-001")
    args = parser.parse_args()
    port_name = select_port(parser, args.port)
    window = tk.Tk()
    WearRepeat(window, port_name, args.device_code)
    window.mainloop()


if __name__ == "__main__":
    main()
