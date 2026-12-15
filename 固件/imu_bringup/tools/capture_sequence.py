"""Capture a guided, continuous IMU sequence without changing the CSV schema."""

import argparse
from datetime import datetime
import statistics
import time
import tkinter as tk
from tkinter import ttk

import serial

from capture_pose import ANSI, HEADER, ROOT, parse_sample, select_port


STAGES = ("平视", "轻度低头", "重度低头", "恢复平视", "摘下装置并放稳")
SECONDS = 8
CSV_HEADER = ",".join(HEADER)


def build_report(times, stages, faults, firmware_banner, completed, angle_rows):
    baseline = times[0]
    span = times[-1] - baseline
    intervals = [b - a for a, b in zip(times, times[1:]) if b > a]
    lines = [
        "采集方式：真人佩戴，USB 串口连续采集",
        "完成状态：" + ("已录完全部提示" if completed else "提前结束或中断"),
        f"有效 CSV 行数：{len(times)}",
        f"有效角度行数（angle_valid=1）：{angle_rows}",
        f"样本覆盖：{span / 1e6:.3f} 秒",
        f"平均采样率：{(len(times) - 1) * 1e6 / span:.2f} Hz（固件标称 20 Hz）",
        f"中位采样间隔：{statistics.median(intervals) / 1000:.3f} ms",
        f"最大采样间隔：{max(intervals) / 1000:.3f} ms",
        f"超过 75 ms 的间隔数：{sum(delta > 75000 for delta in intervals)}",
        "",
        "CSV 第 1 行是表头，第 2 行为 0 秒。提示区间的行号包含首尾。",
        "区间记录的是提示时间。动作过渡和实际到位时刻可参考波形或现场记录。",
    ]
    positions = {stamp: index + 2 for index, stamp in enumerate(times)}
    for index, (name, start) in enumerate(stages):
        first = positions[start]
        last = positions[stages[index + 1][1]] - 1 if index + 1 < len(stages) else len(times) + 1
        end = times[last - 2]
        lines.append(f"{name}    {(start - baseline) / 1e6:.3f} 至 {(end - baseline) / 1e6:.3f} s    CSV {first}–{last} 行")
    lines.extend([
        "",
        "uptime_us：设备开机起的微秒。相对采集时间 = (uptime_us - 第一行 uptime_us) / 1000000。",
        "ax_raw / ay_raw / az_raw：加速度原始计数，每计数 0.000061 g。",
        "gx_raw / gy_raw / gz_raw：角速度原始计数，每计数 0.00875 °/s。",
        "pitch_deg / roll_deg：估算俯仰角与横滚角，单位 °。",
        "pitch_rel_deg / roll_rel_deg：相对本次静止校准参考的俯仰角与横滚角，单位 °。",
        "gx_dps / gy_dps / gz_dps：扣除静态零偏的角速度，单位 °/s。",
        "acc_norm_g：加速度模长，单位 g。calibrated、angle_valid、acc_usable 为 0/1 标志。",
        "",
        "0.2.0-bench 的类别和秒数固定。从 0.3.0-wear 起，进入佩戴会话后由设备计算，"
        "以同次上报为准。battery=255 表示未测量。请勿将算法输出当成人工标签。",
    ])
    if firmware_banner:
        lines.append(f"本机串口启动信息：{firmware_banner}")
    if angle_rows < len(times):
        lines.append("angle_valid=0 的行保留固件原值，角度不可用。可使用六轴原始计数。")
    if faults:
        lines.append("采集异常：" + "；".join(faults))
    return "\n".join(lines) + "\n"


class Recorder:
    def __init__(self, window, port_name):
        self.window = window
        self.port = serial.Serial(baudrate=115200, timeout=0, write_timeout=0.15)
        self.port.port = port_name
        self.port.dtr = self.port.rts = False
        self.buffer = b""
        self.samples = []
        self.stages = []
        self.faults = []
        self.firmware_banner = ""
        self.ready = False
        self.started_at = None
        self.stage_index = -1
        self.stage_pending = False
        self.finished = False
        self.next_open = 0.0
        self.next_enable = 0.0

        stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
        self.folder = ROOT / "连续动作记录" / stamp
        self.folder.mkdir(parents=True, exist_ok=False)
        self.log = (self.folder / "串口.log").open("xb", buffering=0)

        window.title("NeckMonitor 真人佩戴采集")
        window.geometry("585x315")
        window.protocol("WM_DELETE_WINDOW", self.close)
        ttk.Label(window, text="NeckMonitor 连续动作采集", font=("Microsoft YaHei UI", 18)).pack(pady=(18, 8))
        ttk.Label(
            window,
            text="可先把装置放稳等待校准，再戴好、平视，保持 USB 连接。\n点击开始后，每次屏幕提示切换动作。摘下时保持 USB 连接。",
            justify="center",
        ).pack()
        self.status = tk.StringVar(value=f"正在连接 {port_name}")
        ttk.Label(window, textvariable=self.status, font=("Microsoft YaHei UI", 13)).pack(pady=18)
        self.action = ttk.Button(window, text="开始连续采集", state="disabled", command=self.start)
        self.action.pack()
        self.raw_action = ttk.Button(
            window, text="只录原始六轴（允许角度为空）", state="disabled",
            command=lambda: self.start(allow_uncalibrated=True),
        )
        self.raw_action.pack(pady=(8, 0))
        window.after(25, self.poll)

    def start(self, allow_uncalibrated=False):
        if not self.port.is_open or (not self.ready and not allow_uncalibrated):
            return
        self.port.reset_input_buffer()
        self.buffer = b""
        self.started_at = time.monotonic()
        self.action.config(text="提前结束并保存", command=lambda: self.finish(False))
        self.action.config(state="normal")
        self.raw_action.config(state="disabled")
        self.update_cue(self.started_at)

    def update_cue(self, now):
        elapsed = now - self.started_at
        index = int(elapsed // SECONDS)
        if index >= len(STAGES):
            self.finish(True)
        elif index != self.stage_index:
            self.stage_index = index
            self.stage_pending = True
            self.status.set(f"{STAGES[index]}    {index * SECONDS}–{(index + 1) * SECONDS} 秒")
            self.window.bell()

    def poll(self):
        if self.finished:
            return
        now = time.monotonic()
        if self.started_at is not None:
            self.update_cue(now)
            if self.finished:
                return
        try:
            if not self.port.is_open and now >= self.next_open:
                self.port.open()
                self.next_enable = now
            if self.port.is_open:
                self.read_port(now)
        except serial.SerialException:
            self.port.close()
            self.buffer = b""
            self.ready = False
            if self.started_at is not None:
                self.faults.append("录制中串口断开")
                self.finish(False)
                return
            self.action.config(state="disabled")
            self.raw_action.config(state="disabled")
            self.status.set("等待 USB 串口。请检查线缆或按 RESET。")
            self.next_open = now + 1
        self.window.after(25, self.poll)

    def read_port(self, now):
        chunk = self.port.read(self.port.in_waiting)
        if chunk:
            self.log.write(chunk)
            pieces = (self.buffer + chunk).split(b"\n")
            self.buffer = pieces.pop()[-65536:]
            for line in pieces:
                self.read_line(ANSI.sub("", line.decode("utf-8", "replace")).strip())
                if self.finished:
                    return
        if not self.ready and now >= self.next_enable:
            self.next_enable = now + 3
            try:
                self.port.write(b"v\n")
            except serial.SerialTimeoutException:
                pass

    def read_line(self, line):
        if "fw=" in line and "session=" in line:
            self.firmware_banner = line.split("fw=", 1)[1]
        if line.startswith("uptime_us,") and line != CSV_HEADER:
            self.faults.append("接收到未知 CSV 表头")
        sample = parse_sample(line)
        if sample is None:
            return
        if self.started_at is None:
            ready = sample["calibrated"] and sample["angle_valid"]
            if self.ready != ready or not ready:
                self.ready = ready
                self.status.set("校准完成，可以开始" if ready else "校准中，请保持平视静止")
                self.action.config(state="normal" if ready else "disabled")
                self.raw_action.config(state="disabled" if ready else "normal")
            return
        uptime = sample["uptime_us"]
        if self.samples and uptime <= self.samples[-1][0]:
            self.faults.append("检测到设备时间重启")
            self.finish(False)
            return
        self.samples.append((uptime, line))
        if self.stage_pending:
            self.stages.append((STAGES[self.stage_index], uptime))
            self.stage_pending = False

    def finish(self, completed):
        if self.finished:
            return
        self.finished = True
        if self.port.is_open:
            try:
                self.port.write(b"q\n")
            except serial.SerialException:
                pass
            self.port.close()
        self.log.close()
        if len(self.samples) >= 2:
            (self.folder / "连续动作.csv").write_text(
                CSV_HEADER + "\n" + "\n".join(line for _, line in self.samples) + "\n",
                encoding="ascii",
            )
            (self.folder / "采集说明.txt").write_text(
                build_report(
                    [uptime for uptime, _ in self.samples], self.stages, self.faults,
                    self.firmware_banner, completed and len(self.stages) == len(STAGES),
                    sum(line.split(",")[8] == "1" for _, line in self.samples),
                ),
                encoding="utf-8",
            )
            self.status.set(f"已保存 {len(self.samples)} 行，采集结束")
        else:
            self.status.set("没有收到完整动作数据，已保留串口日志")
        self.action.config(text="关闭", command=self.window.destroy)
        self.raw_action.config(state="disabled")
        print(self.folder, flush=True)

    def close(self):
        self.finish(False)
        self.window.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port")
    args = parser.parse_args()
    args.port = select_port(parser, args.port)
    window = tk.Tk()
    Recorder(window, args.port)
    window.mainloop()


if __name__ == "__main__":
    main()
