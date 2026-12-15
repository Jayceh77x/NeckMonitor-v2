"""BLE control and verified download of local IMU recordings. No cloud requests."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
import time
import zlib

from generate_network_config import load_values

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parent / "_tmp" / "wireless-capture"
BEIJING = timezone(timedelta(hours=8))
ROW = struct.Struct("<q6h4B8f")
SERVICE = "4e439010-8541-4ea2-b571-a038fe1124ba"
SESSION = SERVICE.replace("9010", "9011")
DATA = SERVICE.replace("9010", "9012")


@dataclass(frozen=True)
class Status:
    state: str
    rid: str
    count: int
    crc: str
    start_us: int
    wall_ms: int
    now_us: int
    ready: bool
    drops: int

    @classmethod
    def parse(cls, raw):
        version, state, rid, n, crc, start, wall, now, ready, drops = raw.decode("ascii").split()
        if (version != "NM1" or not re.fullmatch("[0-9a-f]{8}", rid)
                or not re.fullmatch("[0-9a-f]{8}", crc) or not 0 <= int(n) <= 4608
                or state not in {"empty", "recording", "saved", "partial", "erasing", "fault", "torn"}
                or (state == "torn" and int(n) != 0)):
            raise ValueError("Unexpected recorder response")
        return cls(state, rid, int(n), crc, int(start), int(wall), int(now), ready == "1", int(drops))


def link_status(raw):
    """Validate a read-only authenticated telemetry response, independent of NM1."""
    try:
        info = json.loads(raw)
    except ValueError:
        raise ValueError("设备未返回上报状态，请检查是否已烧录 0.4.0 或后续版本。") from None
    bounds = {"wifi": 1, "time": 1, "mqtt": 1, "ready": 1, "pending": 200,
              "drops": 2**32-1, "acked": 2**32-1, "ts": 2**31-1, "class": 3,
              "delta": 60, "msg_id": 65535}
    if (not isinstance(info, dict)
            or set(info) != set(bounds) | {"fw", "phase", "session_id", "pitch"}
            or any(type(info[k]) is not int or not 0 <= info[k] <= limit for k, limit in bounds.items())
            or type(info["pitch"]) is not int or abs(info["pitch"]) > 18000
            or info["phase"] not in ("idle", "reference", "wearing", "ending")
            or not isinstance(info["fw"], str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", info["fw"])
            or not isinstance(info["session_id"], str)
            or (info["acked"] and not (info["ts"] and info["msg_id"] and
                                        re.fullmatch(r"[0-9a-f]{12}", info["session_id"])))
            or (not info["acked"] and (info["session_id"] or info["ts"] or info["msg_id"]))):
        raise ValueError("设备上报状态格式有误")
    return info


def describe_link(info):
    phase = {"idle": "待机", "reference": "请平视，等待参考和校时",
             "wearing": "佩戴中", "ending": "正在结束"}[info["phase"]]
    flags = "  ".join(name + ("正常" if info[key] else "未就绪") for key, name in
                      (("wifi", "Wi-Fi "), ("time", "校时"), ("mqtt", "MQTT "), ("ready", "采样窗")))
    result = f'固件 {info["fw"]}  {phase}\n{flags}\n已确认 {info["acked"]} 条，待确认 {info["pending"]} 条，丢弃 {info["drops"]} 条'
    if info["acked"]:
        when = datetime.fromtimestamp(info["ts"], BEIJING).strftime("%Y-%m-%d %H:%M:%S")
        result += (f'\n最近 MQTT 确认对应的事件为北京时间 {when}，会话 {info["session_id"]}'
                   f'，类别 {info["class"]}，新增 {info["delta"]} 秒，消息号 {info["msg_id"]}')
    return result


class Device:
    def __init__(self, client, security):
        self.client = client
        self.security = security

    async def exchange(self, uuid, data):
        await self.client.write_gatt_char(uuid, data, response=True)
        return bytes(await self.client.read_gatt_char(uuid, use_cached=False))

    async def authenticate(self):
        reply = None
        for _ in range(3):
            msg = self.security.security_session(reply)
            if msg is None:
                return
            raw = await self.exchange(SESSION, msg.encode("latin-1"))
            reply = raw.decode("latin-1")
        raise RuntimeError("BLE verification failed")

    async def request(self, data):
        raw = await self.exchange(DATA, self.security.encrypt_data(data))
        return self.security.decrypt_data(raw)

    async def status(self, command=b"S"):
        return Status.parse(await self.request(command))

    async def start(self):
        before = await self.status()
        if before.state != "empty" or not before.ready:
            raise RuntimeError("需要空闲记录区和近期有效的已校准样本，请先查询状态。")
        return await self.status(struct.pack("<cq", b"R", time.time_ns() // 1_000_000))


@asynccontextmanager
async def connect(name):
    from bleak import BleakClient, BleakScanner
    sdk = Path(os.getenv("NM_PROV_TOOL", PROJECT / "managed_components/espressif__network_provisioning/tool/esp_prov"))
    if not (sdk / "security/security1.py").is_file() or not os.getenv("IDF_PATH"):
        raise RuntimeError("未找到 ESP-IDF 配网工具。请检查 IDF_PATH 和 NM_PROV_TOOL。")
    if str(sdk) not in sys.path:
        sys.path.insert(0, str(sdk))
    from security.security1 import Security1
    secret = load_values(Path(os.getenv("NM_CAPTURE_ENV", PROJECT / ".env"))).get("BLE_PROV_POP")
    if not secret:
        raise RuntimeError("本机缺少配网码，请检查 NM_CAPTURE_ENV 指向的私有文件。")
    if name:
        dev = await BleakScanner.find_device_by_filter(
            lambda d, a: (a.local_name or d.name) == name, timeout=14)
    else:
        nearby = await BleakScanner.discover(timeout=5, return_adv=True)
        boards = [d for d, a in nearby.values() if re.fullmatch(r"NM_REC_[0-9A-F]{6}", a.local_name or d.name or "")]
        if len(boards) > 1:
            raise RuntimeError("发现多块板，请用 --name 指定 NM_REC_ 后缀。")
        dev = boards[0] if boards else None
    if not dev:
        raise RuntimeError("未找到采集广播。请检查电源和蓝牙，轻按 BOOT 约 0.4 秒后重试。")
    async with BleakClient(dev, timeout=18, winrt={"use_cached_services": False}) as client:
        if not client.services.get_service(SERVICE):
            raise RuntimeError("目标设备未提供采集服务")
        preference = None
        if sys.platform == "win32":
            # Optional WinRT hint. Bleak versions without this handle still work.
            try:
                from winrt.windows.devices.bluetooth import BluetoothLEPreferredConnectionParameters as Params
                preference = client._backend._requester.request_preferred_connection_parameters(
                    Params.throughput_optimized)
            except (ImportError, AttributeError, OSError, RuntimeError):
                pass
        try:
            device = Device(client, Security1(secret, False))
            await asyncio.wait_for(device.authenticate(), 15)
            yield device
        finally:
            if preference is not None:
                preference.close()


def check_record(info, raw):
    if len(raw) != info.count * ROW.size or f"{zlib.crc32(raw):08x}" != info.crc:
        raise ValueError("传输长度或 CRC32 错误，请重新下载。设备记录已保留。")
    stamps = []
    for row in ROW.iter_unpack(raw):
        stamp = row[0]
        if not (info.start_us <= stamp < info.start_us + 150_000_000) or (stamps and stamp <= stamps[-1]):
            raise ValueError("设备时间异常")
        if any(v not in (0, 1) for v in row[7:10]) or row[10] != 0:
            raise ValueError("样本标志异常")
        if row[8] and not all(math.isfinite(x) for x in row[11:]):
            raise ValueError("有效角度包含非有限值")
        stamps.append(stamp)
    return stamps


async def download(device, info, progress=None, batch=8, cache=None):
    if info.state not in ("saved", "partial") or not info.count:
        raise RuntimeError("尚无可下载的记录")
    if batch not in range(1, 9):
        raise ValueError("Bad batch size")
    data = bytearray()
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
        path = cache / f"{info.rid}-{info.crc}-{info.count}.part"
        if path.exists():
            data.extend(path.read_bytes())
            valid_bytes = min(len(data) // ROW.size, info.count) * ROW.size
            del data[valid_bytes:]
            path.write_bytes(data)
    for pos in range(len(data) // ROW.size, info.count, batch):
        n = min(batch, info.count - pos)
        req = struct.pack("<cIIB", b"D", int(info.rid, 16), pos, n)
        chunk = await asyncio.wait_for(device.request(req), timeout=10)
        if len(chunk) != n * ROW.size:
            raise ValueError(f"第 {pos + 1} 个样本起的数据块长度错误，重连后可用 --batch 1 重试。")
        data.extend(chunk)
        if cache is not None:
            with path.open("ab") as fp:
                fp.write(chunk)
        if progress and ((pos // batch) % 25 == 0 or pos + n == info.count):
            progress(pos + n, info.count)
    try:
        check_record(info, data)
    finally:
        if cache is not None:
            path.unlink(missing_ok=True)
    return bytes(data)


def csv_line(row):
    # Same column order, units, invalid-angle handling and precision as main.c.
    prefix = ",".join(map(str, row[:9]))
    values = row[11:18] if row[8] else [math.nan] * 7
    angles = ",".join(f"{x:.3f}" for x in values[:4])
    rates = ",".join(f"{x:.4f}" for x in values[4:])
    return f"{prefix},{angles},{rates},{row[18]:.5f},{row[9]}"


def save_record(info, raw, orientation, code, events=None, root=ROOT):
    from bisect import bisect_left
    from capture_sequence import CSV_HEADER
    from wear_plans import PHASES
    stamps = check_record(info, raw)
    if not stamps:
        raise ValueError("空记录")
    rows = [csv_line(row) for row in ROW.iter_unpack(raw)]
    start = datetime.fromtimestamp(info.wall_ms / 1000, BEIJING).isoformat(timespec="milliseconds") if info.wall_ms else "未校时，需现场补记"
    relative = [(us - info.start_us) / 1e6 for us in stamps]
    offsets = [(us - stamps[0]) / 1e6 for us in stamps]
    intervals = [(b - a) / 1000 for a, b in zip(stamps, stamps[1:])]
    hz = (len(stamps) - 1) / offsets[-1] if intervals else 0
    faults = []
    if info.state != "saved":
        faults.append("录制中断，仅恢复已提交的完整页")
    if info.drops or max(intervals, default=0) > 75 or relative[0] > .075 or relative[-1] < 149.925:
        faults.append("存在缺帧或超时，请核对后再用于训练")
    if not events:
        events = {}
    if events and events.get("rid") != info.rid:
        raise ValueError("动作标记属于另一份录制")
    guide_stop = events.get("guide_stop")
    if (guide_stop is not None and
            (type(guide_stop) not in (int, float) or not math.isfinite(guide_stop) or
             not 0 <= guide_stop <= 150)):
        raise ValueError("实际引导结束时刻异常")
    issues = []
    if info.state != "saved":
        issues.append("partial")
    if info.drops:
        issues.append("drops")
    if max(intervals, default=0) > 75:
        issues.append("sample_gap")
    if relative[0] > .075:
        issues.append("late_start")
    if relative[-1] < 149.925:
        issues.append("short_record")
    if guide_stop is not None and guide_stop < 150:
        issues.append("guide_stopped")
        faults.append("引导提前停止，后续计划动作不能作为已执行动作")
    quality = {
        "complete": not issues,
        "publishable": not issues,
        "issues": issues,
        "time_origin": "recording_start_us",
        "first_frame_offset_s": round(relative[0], 6),
        "guide_stop": guide_stop,
    }
    first = datetime.fromtimestamp((info.wall_ms + relative[0] * 1000) / 1000, BEIJING).isoformat(timespec="milliseconds") if info.wall_ms else "未知"
    text = [
        f"设备代号 {code}    录制格式 NM1（不含固件版本，请另记）    记录 {info.rid}",
        f"佩戴方向或测试方式 {orientation or '未填写，需补记'}",
        f"录制起点（北京时间，约） {start}    首帧（约） {first}",
        f"时钟来源 {events.get('clock', '设备系统时钟或启动端提供，来源待核对')}",
        f"状态 {info.state}    {len(stamps)} 个样本    覆盖 {offsets[-1]:.3f} 秒",
        f"标称 20 Hz    实测 {hz:.3f} Hz    最大间隔 {max(intervals, default=0):.3f} ms",
        f"超过 75 ms 的间隔 {sum(x > 75 for x in intervals)}    队列丢帧 {info.drops}",
        f"有效角度 {sum(row.split(',')[8] == '1' for row in rows)} 行    原始帧 CRC32 {info.crc} 已核对",
        *faults,
        "CSV 第 1 行是表头，第 2 行是第一个样本。uptime_us 从开机起计，单位微秒。",
        "加速度原始计数 × 0.000061 g，角速度原始计数 × 0.00875 °/s。",
        "pitch/roll 单位 °，rel 为相对静止校准参考的角度。angle_valid=0 时角度不可用。",
        "校正后三轴角速度单位 °/s，acc_norm_g 单位 g。三个标志位为 0 或 1。",
        "NM1 不含云端分类和时长。请以同次 IoTDA 上报为准，battery=255 表示未测量。",
        "数据来自板载 Flash，由蓝牙取回。采集日志为板端数据还原，未采集 USB 原始串口日志。",
        f"质量门 {'通过' if quality['publishable'] else '需复核'}    原因 {','.join(issues) or '无'}",
    ]
    parts = ["时间以录制倒计时结束为 0 秒，CSV 行号包含首尾。",
             "实际提示区间（仍不能代替实际动作标记）" if events.get("cues")
             else "计划提示区间（不能代替实际动作标记）"]
    schedule_end = guide_stop if guide_stop is not None else 150
    phases = events.get("cues") or events.get("phases", PHASES)
    phases = [phase for phase in phases if 0 <= phase[0] < schedule_end]
    if events.get("plan"):
        text.append("引导方案 " + events["plan"])
    if events.get("guided"):
        for (sec, name), (end, _) in zip(phases, (*phases[1:], (schedule_end, ""))):
            a, b = bisect_left(relative, sec), bisect_left(relative, end)
            span = f"CSV {a+2}–{b+1} 行" if a < b else "无样本"
            parts.append(f"{name}\t{sec}–{end} s\t{span}")
    else:
        parts.append("本次没有同步引导，不自动推断姿势。")
    parts.append("\n现场观察或手动估计（标记对应其后首个样本）")
    for sec, name, kind in events.get("marks", []):
        i = bisect_left(relative, sec)
        pos = f"CSV 第 {i+2} 行" if 0 <= sec and i < len(rows) else "采样区间之外"
        parts.append(f"{name}\t{kind}\t约 {sec:.2f} s\t{pos}")
    if not events.get("marks"):
        parts.append("无现场标记")
    folder = root / (info.rid + "_" + datetime.now(BEIJING).strftime("%Y%m%d_%H%M%S_%f"))
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "samples.bin").write_bytes(raw)
    (folder / "连续动作.csv").write_text(CSV_HEADER + "\n" + "\n".join(rows) + "\n", encoding="ascii")
    (folder / "采集说明.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    (folder / "动作时间表.txt").write_text("\n".join(parts) + "\n", encoding="utf-8")
    if events.get("cues"):
        import csv
        cues = [cue for cue in events["cues"] if 0 <= cue[0] < schedule_end]
        with (folder / "提示区间.csv").open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["引导方案", "提示动作", "显示秒", "结束秒_不含", "CSV首行", "CSV末行", "标注性质"])
            for (sec, name), (end, _) in zip(cues, (*cues[1:], (schedule_end, ""))):
                a, b = bisect_left(relative, sec), bisect_left(relative, end)
                writer.writerow([events["plan"], name, sec, end, a+2 if a < b else "",
                                 b+1 if a < b else "", "仅提示，待核实"])
    (folder / "无线采集.log").write_text("\n".join(text + ["--- 采样帧 ---", CSV_HEADER] + rows) + "\n", encoding="utf-8")
    manifest = dict(info.__dict__, sha256=hashlib.sha256(raw).hexdigest(), events=events, quality=quality)
    (folder / "verified.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return folder


def save_events(events):
    ROOT.mkdir(exist_ok=True, parents=True)
    file = ROOT / (events["rid"] + ".json")
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(file)


def load_events(info):
    file = ROOT / (info.rid + ".json")
    if file.exists():
        events = json.loads(file.read_text(encoding="utf-8"))
        if events.get("start_us") == info.start_us and events.get("wall_ms") == info.wall_ms:
            return events
    return {}


def verified_copy(info, root=ROOT):
    for receipt in root.glob(info.rid + "_*/verified.json"):
        try:
            meta = json.loads(receipt.read_text(encoding="utf-8"))
            if any(meta.get(k) != getattr(info, k) for k in ("rid", "start_us", "wall_ms", "count", "crc")):
                continue
            raw = (receipt.parent / "samples.bin").read_bytes()
            check_record(info, raw)
            if info.count and hashlib.sha256(raw).hexdigest() == meta["sha256"]:
                return receipt.parent
        except (ValueError, KeyError, OSError):
            continue
    return None


async def clear_verified(device, info, rid):
    if (info.state not in ("saved", "partial") or rid != info.rid or not verified_copy(info)):
        raise RuntimeError("未找到本机已校验的完整副本，或记录号不符。不会清除板上数据。")
    return await _erase(device, b"C", rid)


async def reset_torn(device, info, confirmation):
    """Never infer an uncommitted record from an old firmware's generic fault."""
    if info.state != "torn" or info.count or confirmation != "RESET-" + info.rid:
        raise RuntimeError("未确认零帧故障或确认码不符，已保留板上数据。")
    current = await device.status()
    if current.state != "torn" or current.count or current.rid != info.rid:
        raise RuntimeError("记录状态已变化，请重新检查。")
    return await _erase(device, b"F", info.rid)


async def _erase(device, command, rid):
    status = await device.status(struct.pack("<cI", command, int(rid, 16)))
    for _ in range(60):
        if status.state != "erasing":
            break
        await asyncio.sleep(.25)
        status = await device.status()
    if status.state != "empty":
        raise RuntimeError(f"清理未确认，请重新查询状态 {status.state}")
    return status


async def command_line(args):
    async with connect(args.name) as device:
        if args.action == "link":
            print(describe_link(link_status(await device.request(b"T"))))
            return
        info = await device.status()
        if args.action == "start":
            info = await device.start()
            if info.state != "recording":
                raise RuntimeError("录制未启动，请重新检查校准状态。")
            save_events(dict(rid=info.rid, start_us=info.start_us, wall_ms=info.wall_ms,
                             clock="电脑蓝牙命令时间估计", orientation=args.orientation, code=args.device_code))
        elif args.action == "get":
            raw = await download(device, info, lambda n, total: print(f"{n}/{total}", flush=True), args.batch, ROOT)
            events = load_events(info)
            print(save_record(info, raw, args.orientation or events.get("orientation"),
                              events.get("code") or args.device_code, events))
        elif args.action == "clear":
            info = await clear_verified(device, info, args.rid)
        elif args.action == "recover":
            info = await reset_torn(device, info, args.confirm)
        if info.state == "torn":
            print(f"首个采样页未提交，无已校验帧。重置会永久清除残片。确认放弃后使用 recover --confirm RESET-{info.rid}")
        print(info)


def main():
    from wear_plans import PLANS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["gui", "status", "link", "start", "get", "clear", "recover"], nargs="?", default="gui")
    parser.add_argument("--confirm", help="RESET-<status token> for zero-frame torn records only")
    parser.add_argument("--name", default=os.getenv("NM_CAPTURE_NAME"), help="NM_REC_ followed by six uppercase hex digits")
    parser.add_argument("--device-code", default="neck-001")
    parser.add_argument("--orientation", default="")
    parser.add_argument("--plan", choices=list(PLANS), default=next(iter(PLANS)))
    parser.add_argument("--rid", help="Only clear a verified copy matching this record ID")
    parser.add_argument("--batch", type=int, default=8, choices=range(1, 9))
    args = parser.parse_args()
    if args.action == "gui":
        from wireless_gui import run
        run(args)
    else:
        asyncio.run(command_line(args))


if __name__ == "__main__":
    main()
