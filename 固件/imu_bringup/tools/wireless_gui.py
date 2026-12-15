"""Local guided wearable recording. All Bluetooth calls stay off the Tk thread."""
import asyncio
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from wear_plans import DURATION, PLANS
from wireless_capture import (ROOT, clear_verified, connect, download, load_events,
                              reset_torn, save_events, save_record, verified_copy)

LABELS = {"empty": "可录制", "recording": "录制中", "saved": "已保存", "partial": "中断，待导出",
          "erasing": "正在清理", "fault": "存储异常，请保留现场",
          "torn": "首个采样页未提交，零帧可导出"}


class Guide:
    def __init__(self, win, args):
        self.win, self.args = win, args
        self.queue = queue.Queue()
        self.busy = False
        self.start = None
        self.phase = -1
        self.folder = ROOT
        self.events = {}
        self.info = None
        win.title("NeckMonitor  ·  无线采集")
        frame = ttk.Frame(win, padding=22)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="佩戴动作采集   /   150 秒", font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
        ttk.Label(frame, text="先让传感器静置校准约 30 秒，检查设备后再戴好。采集中无需 USB 和热点。").pack(anchor="w", pady=6)
        self.orientation = tk.StringVar(value=args.orientation)
        line = ttk.Frame(frame)
        line.pack(fill="x", pady=6)
        ttk.Label(line, text=f"{args.device_code}     佩戴方向 ").pack(side="left")
        self.orientation_entry = ttk.Entry(line, textvariable=self.orientation, width=48)
        self.orientation_entry.pack(side="left", padx=6)
        self.source = tk.StringVar(value="本人估计（约）")
        self.source_box = ttk.Combobox(line, textvariable=self.source, state="readonly", width=16,
                                      values=("旁人现场观察", "本人估计（约）"))
        self.source_box.pack(side="left")
        plan_line = ttk.Frame(frame)
        plan_line.pack(fill="x")
        ttk.Label(plan_line, text="本轮动作  ").pack(side="left")
        self.plan = tk.StringVar(value=args.plan)
        self.plan_box = ttk.Combobox(plan_line, textvariable=self.plan, state="readonly",
                                     values=list(PLANS), width=20)
        self.plan_box.pack(side="left")
        ttk.Label(plan_line, text="  每轮 150 秒。动作以舒适为限，未标记时只记录提示区间。").pack(side="left")
        self.status = tk.StringVar(value="填写设备佩戴位置、USB 口朝向和传感器面朝向，然后检查设备。")
        ttk.Label(frame, textvariable=self.status, wraplength=695, foreground="#175f72").pack(anchor="w", pady=10)
        actions = ttk.Frame(frame)
        actions.pack(fill="x")
        self.buttons = []
        for label, action in [("检查设备", "status"), ("开始录制", "start"), ("取回记录", "get"), ("清除板上已备份记录", "clear")]:
            button = ttk.Button(actions, text=label, command=lambda a=action: self.invoke(a))
            button.pack(side="left", padx=(0, 7))
            self.buttons.append(button)
        ttk.Button(actions, text="打开本机文件夹", command=self.open_folder).pack(side="right")
        self.recover_button = ttk.Button(frame, text="恢复零帧故障…", command=lambda: self.invoke("recover"))
        self.cue = tk.StringVar(value="等待开始")
        ttk.Label(frame, textvariable=self.cue, font=("Microsoft YaHei UI", 22, "bold")).pack(pady=(26, 6))
        self.clock = tk.StringVar(value="录制从倒计时结束时开始")
        ttk.Label(frame, textvariable=self.clock).pack()
        self.bar = ttk.Progressbar(frame, maximum=DURATION, length=680)
        self.bar.pack(fill="x", pady=12)
        marks = ttk.Frame(frame)
        marks.pack(pady=(6, 8))
        self.target = tk.StringVar()
        self.targets = ttk.Combobox(marks, textvariable=self.target, state="readonly", width=24)
        self.targets.pack(side="left", padx=6)
        self.plan_box.bind("<<ComboboxSelected>>", self.select_plan)
        self.select_plan()
        for key, label in (("a", "开始动作"), ("b", "到位或放稳")):
            ttk.Button(marks, text=f"{label}（{key.upper()}）", command=lambda k=label: self.mark(k)).pack(side="left", padx=4)
            for char in (key, key.upper()):
                win.bind("<KeyPress-" + char + ">", lambda e, k=label: self.mark(k))
        self.mark_text = tk.StringVar(value="请观察者在实际动作开始、到位时按 A、B。只有提示的区间不会标为实测。")
        ttk.Label(frame, textvariable=self.mark_text).pack(pady=5)
        win.protocol("WM_DELETE_WINDOW", self.close)
        self.tick()

    def select_plan(self, event=None):
        self.plan_name = self.plan.get()
        self.phases = PLANS[self.plan.get()]
        self.targets.config(values=[name for _, name in self.phases])
        self.target.set(self.phases[0][1])
        self.cue.set("起始动作 · " + self.target.get())

    def open_folder(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(self.folder))
        else:
            self.status.set(str(self.folder))

    def close(self):
        if self.busy or self.start is not None:
            if not messagebox.askyesno("关闭采集窗口", "退出会停止本机引导或传输。已启动的板上录制仍会继续，确认退出吗？"):
                return
        if self.start is not None:
            elapsed = time.monotonic() - self.start
            self.events["guide_stop"] = round(max(0, min(DURATION, elapsed)), 3)
            save_events(self.events)
            self.start = None
        self.win.destroy()

    def invoke(self, action):
        if self.busy or self.start is not None:
            return
        if action == "start" and not self.orientation.get().strip():
            self.status.set("请先填写佩戴方向。")
            return
        rid = None
        if action == "recover":
            if not self.info or self.info.state != "torn" or self.info.count:
                return
            rid = self.info.rid
            if not messagebox.askyesno("首个采样页写入中断", f"故障号 {rid}。没有已提交的有效帧。是否放弃未提交残片？",
                                       default="no"):
                return
            if not messagebox.askyesno("最后确认", "清除该记录区后无法找回残片。确定继续吗？", default="no"):
                return
        if action == "clear":
            if not self.info or not verified_copy(self.info):
                self.status.set("请先取回记录。只有本机副本校验通过后才能清除。")
                return
            rid = self.info.rid
            if not messagebox.askyesno("清除板上记录", f"本机已保存 {rid}。确定清除板上这一份，准备下次采集吗？"):
                return
        self.busy = True
        self.recover_button.pack_forget()
        self.win.focus_set()
        self.status.set("正在连接并验证设备…")
        self.set_actions(False)
        params = action, rid, self.orientation.get().strip(), self.source.get()
        threading.Thread(target=self.worker, args=params, daemon=True).start()

    def set_actions(self, enabled):
        self.orientation_entry.config(state="normal" if enabled else "disabled")
        self.source_box.config(state="readonly" if enabled else "disabled")
        self.plan_box.config(state="readonly" if enabled else "disabled")
        for button in self.buttons:
            button.config(state="normal" if enabled else "disabled")

    def worker(self, *params):
        try:
            asyncio.run(self.perform(*params))
        except Exception as exc:
            message = str(exc)[:155]
            if "powered on" in message or "POWERED_OFF" in message:
                message = "请先打开电脑蓝牙。"
            elif isinstance(exc, (ConnectionError, TimeoutError)):
                message = "蓝牙连接中断。请先检查设备状态，已保存的记录可点「取回记录」续传。"
            self.queue.put(("error", message or "连接失败，请检查设备状态。"))
        finally:
            self.queue.put(("idle", None))

    async def perform(self, action, rid, orientation, source):
        async with connect(self.args.name) as device:
            info = await device.status()
            if action == "start":
                if info.state != "empty" or not info.ready:
                    self.queue.put(("status", info))
                    return
                before = time.monotonic()
                info = await device.start()
                after = time.monotonic()
                if info.state != "recording":
                    self.queue.put(("status", info))
                    return
                # Refine host/board clock correspondence using the shortest round trip.
                best = (after - before, (after + before) / 2 + (info.start_us - info.now_us) / 1e6)
                for _ in range(2):
                    before = time.monotonic()
                    synced = await device.status()
                    after = time.monotonic()
                    best = min(best, (after - before, (before + after) / 2 + (info.start_us - synced.now_us) / 1e6))
                events = dict(rid=info.rid, start_us=info.start_us, wall_ms=info.wall_ms,
                              clock="电脑蓝牙命令时间估计", guided=True, orientation=orientation,
                              source=source, code=self.args.device_code, marks=[], sync_rtt_s=round(best[0], 4),
                              plan=self.plan_name, phases=self.phases, cues=[], guide_stop=None)
                save_events(events)
                self.queue.put(("armed", (info, best[1], events)))
            elif action == "get":
                def progress(n, total):
                    self.queue.put(("progress", (n, total)))
                raw = await download(device, info, progress, self.args.batch, ROOT)
                events = load_events(info)
                folder = save_record(info, raw, events.get("orientation") or orientation,
                                     events.get("code") or self.args.device_code, events)
                self.queue.put(("done", (info, folder)))
            elif action == "clear":
                self.queue.put(("status", await clear_verified(device, info, rid)))
            elif action == "recover":
                self.queue.put(("status", await reset_torn(device, info, "RESET-" + rid)))
            else:
                self.queue.put(("status", info))

    def mark(self, kind):
        if self.start is None:
            return
        elapsed = time.monotonic() - self.start
        if not 0 <= elapsed < DURATION:
            return
        label = self.target.get()
        self.events["marks"].append((round(elapsed, 3), label, self.events["source"] + " · " + kind))
        save_events(self.events)
        self.mark_text.set(f"{label}   {kind}   约 {elapsed:.2f} 秒    共 {len(self.events['marks'])} 个标记")

    def tick(self):
        while not self.queue.empty():
            kind, value = self.queue.get_nowait()
            if kind == "idle":
                self.busy = False
                self.set_actions(self.start is None)
            elif kind == "error":
                self.status.set(value)
            elif kind == "status":
                self.info = value
                if value.state == "torn":
                    self.recover_button.pack(pady=5)
                if value.state == "empty":
                    self.cue.set("等待开始")
                    self.bar["value"] = 0
                    self.clock.set("录制从倒计时结束时开始")
                    self.status.set("已校准，板上记录区为空。戴好装置后可开始录制。" if value.ready
                                    else "记录区为空，未收到近期有效帧。先静置校准约 30 秒，若持续未就绪请检查传感器连接。")
                else:
                    self.status.set(f"{LABELS[value.state]}   ·   {value.count} 帧   ·   记录号 {value.rid}")
            elif kind == "armed":
                self.info, self.start, self.events = value
                self.phase = -1
                self.mark_text.set("在实际动作开始、到位时按 A、B，标记会自动保存。")
                self.status.set("板上独立录制中，请按提示自然完成动作。录完后将自动连接取回。")
            elif kind == "progress":
                n, total = value
                self.status.set(f"蓝牙取回中    {n} / {total} 帧")
                self.bar["value"] = DURATION * n / total
            elif kind == "done":
                self.info, self.folder = value
                self.cue.set("已取回" if self.info.state == "saved" else "已取回中断记录")
                self.bar["value"] = DURATION
                self.clock.set(f"{self.info.count} 帧   ·   CRC32 校验通过   ·   记录仍保存在板上")
                self.status.set(str(self.folder))
        if self.start is not None:
            elapsed = time.monotonic() - self.start
            self.bar["value"] = max(0, min(DURATION, elapsed))
            if elapsed < 0:
                self.cue.set(f"准备   {int(-elapsed)+1}")
            elif elapsed < DURATION:
                index = max(i for i, (t, _) in enumerate(self.phases) if t <= elapsed)
                if self.phase != index:
                    self.phase = index
                    self.target.set(self.phases[index][1])
                    self.cue.set(self.phases[index][1])
                    self.events["cues"].append((round(elapsed, 3), self.target.get()))
                    save_events(self.events)
                    self.win.bell()
                until, upcoming = self.phases[index+1] if index+1 < len(self.phases) else (DURATION, "结束")
                self.clock.set(f"{elapsed:.1f} / 150 秒   ·   本段剩余 {until - elapsed:.1f} 秒   ·   下一步 {upcoming}")
            elif elapsed > DURATION + 1 and not self.busy:
                self.events["guide_stop"] = float(DURATION)
                save_events(self.events)
                self.start = None
                self.cue.set("动作结束")
                self.clock.set("等待蓝牙取回，若中途断开可点「取回记录」")
                self.invoke("get")
        self.win.after(70, self.tick)


def run(args):
    win = tk.Tk()
    Guide(win, args)
    win.mainloop()
