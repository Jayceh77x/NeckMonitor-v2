"""Offline checks for 20 Hz records, BLE interruptions and local clear guards."""
import asyncio
import csv
import json
from dataclasses import replace
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import wireless_capture as wc
from capture_sequence import CSV_HEADER
from capture_wear_repeat import PHASES
from wear_plans import PLANS
from review_wear import review


def frame(i):
    return wc.ROW.pack(8_000_000 + i * 50_000, -32768, 0, 32767, -4, 5, 6, 1, 1, 1, 0,
                       -1.25, 2.5, 3.25, -4.5, .25, -1.5, 1., 1.125)


def record(count):
    raw = b"".join(frame(i) for i in range(count))
    return wc.Status("saved", "deadbeef", count, f"{zlib.crc32(raw):08x}", 8000000,
                     1797162770997, 178000000, True, 0), raw


class FakeLink:
    def __init__(self, data):
        self.data = data
        self.requests = []

    async def request(self, packet):
        op, rid, first, n = struct.unpack("<cIIB", packet)
        assert op == b"D" and rid == 0xDEADBEEF
        self.requests.append(first)
        return self.data[first * 56:(first+n) * 56]


class WirelessTests(unittest.TestCase):
    def test_link_diagnostics(self):
        info = dict(fw="0.4.0", wifi=1, time=1, mqtt=1, ready=1, phase="wearing",
                    pitch=2450, pending=0, drops=0, acked=1, ts=1797178109,
                    session_id="0123456789ab", delta=3, msg_id=101, **{"class": 1})
        parsed = wc.link_status(json.dumps(info).encode())
        self.assertIn("2026-12-14 00:08:29", wc.describe_link(parsed))
        for bad in (dict(info, delta=61), dict(info, acked=0), dict(info, mqtt=-1), {}):
            with self.assertRaises(ValueError):
                wc.link_status(json.dumps(bad))
        with self.assertRaises(ValueError):
            wc.link_status(b"NM1 empty 00000000 0 00000000 0 0 1 1 0")
        idle = dict(info, phase="idle", acked=0, msg_id=0, ts=0, session_id="")
        self.assertIn("待机", wc.describe_link(wc.link_status(json.dumps(idle))))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_wire_format_and_bounds(self):
        self.assertEqual(wc.ROW.size, 56)
        s = wc.Status.parse(b"NM1 saved deadbeef 3000 55da2ace 8000000 0 170000000 1 4")
        self.assertEqual((s.count, s.wall_ms, s.drops), (3000, 0, 4))
        for bad in (b"NM2 saved deadbeef 3 55da2ace 8 0 10 1 4", b"NM1 saved ../cache 3 55da2ace 8 0 10 1 4"):
            with self.assertRaises(ValueError):
                wc.Status.parse(bad)
        row = list(wc.ROW.unpack(frame(0)))
        self.assertEqual(wc.csv_line(row),
                         "8000000,-32768,0,32767,-4,5,6,1,1,-1.250,2.500,3.250,-4.500,0.2500,-1.5000,1.0000,1.12500,1")
        row[8] = 0
        self.assertEqual(wc.csv_line(row).split(",")[9:16], ["nan"] * 7)

    def test_full_csv_and_markers(self):
        info, raw = record(3000)
        events = dict(rid=info.rid, guided=True, marks=[[10.013, "轻微低头", "开始"], [150, "结束", "到位"]])
        folder = wc.save_record(info, raw, "台架", "test", events, self.root)
        with (folder / "连续动作.csv").open("r", encoding="ascii") as fp:
            rows = list(csv.reader(fp))
        self.assertEqual(rows[0], CSV_HEADER.split(","))
        self.assertEqual(len(rows), 3001)
        self.assertTrue(all(len(r) == 18 for r in rows))
        timeline = (folder / "动作时间表.txt").read_text("utf-8")
        for (start, name), (end, _) in zip(PHASES, (*PHASES[1:], (150, ""))):
            self.assertIn(f"{name}\t{start}–{end} s\tCSV {start*20+2}–{end*20+1} 行", timeline)
        self.assertIn("CSV 第 203 行", timeline)
        self.assertIn("采样区间之外", timeline)
        self.assertEqual(wc.verified_copy(info, self.root), folder)
        (folder / "samples.bin").write_bytes(raw[:-1])
        self.assertIsNone(wc.verified_copy(info, self.root))

    def test_partial_never_invents_labels_or_wall_time(self):
        info, raw = record(72)
        info = replace(info, wall_ms=0, state="partial")
        folder = wc.save_record(info, raw, "", "test", root=self.root)
        text = (folder / "采集说明.txt").read_text("utf-8")
        self.assertIn("录制中断", text)
        self.assertIn("未校时", text)
        self.assertNotIn("自然平视", (folder / "动作时间表.txt").read_text("utf-8"))
        with self.assertRaises(ValueError):
            wc.save_record(info, raw, "", "test", {"rid": "aaaaaaaa"}, self.root)

    def test_plans_use_observed_cue_time_not_assumed_frame_count(self):
        info, raw = record(3000)
        raw = raw[:100*56] + raw[101*56:]
        info = replace(info, count=2999, crc=f"{zlib.crc32(raw):08x}")
        for name, phases in PLANS.items():
            self.assertEqual(phases[0][0], 0)
            self.assertTrue(all(a < b < 150 for (a, _), (b, _) in zip(phases, phases[1:])))
            events = dict(rid=info.rid, guided=True, plan=name, phases=phases,
                          cues=[(t + .013, label) for t, label in phases])
            folder = wc.save_record(info, raw, "test", "test", events, self.root)
            with (folder / "提示区间.csv").open(encoding="utf-8-sig") as file:
                spans = list(csv.reader(file))[1:]
            self.assertEqual(len(spans), len(phases))
            self.assertEqual(spans[0][4], "3")
            self.assertEqual(int(spans[1][4]), phases[1][0] * 20 + 2)
            self.assertEqual(spans[-1][5], "3000")
            self.assertTrue(all(row[-1] == "仅提示，待核实" for row in spans))
            self.assertIn("无现场标记", (folder / "动作时间表.txt").read_text("utf-8"))
            summary = list(review(folder))
            self.assertEqual(len(summary), len(phases))
            self.assertEqual(summary[0][8], 0)
            self.assertIn("缺帧", summary[0][9])
            self.assertEqual(summary[-1][9], "通过")
            (folder / "连续动作.csv").write_text("wrong")
            with self.assertRaises(ValueError):
                list(review(folder))

    def test_quality_metadata_actual_cues_and_guide_stop(self):
        info, raw = record(3000)
        events = dict(rid=info.rid, guided=True, plan="test", phases=[],
                      cues=[(.5, "自然平视"), (10.5, "轻度低头")], guide_stop=50.0)
        folder = wc.save_record(info, raw, "台架", "test", events, self.root)
        meta = json.loads((folder / "verified.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["events"]["guide_stop"], 50.0)
        self.assertEqual(meta.get("quality", {}).get("publishable"), False)
        self.assertIn("guide_stopped", meta.get("quality", {}).get("issues", []))
        self.assertEqual(meta.get("quality", {}).get("time_origin"), "recording_start_us")
        timeline = (folder / "动作时间表.txt").read_text("utf-8")
        self.assertIn("自然平视\t0.5–10.5 s", timeline)
        with (folder / "提示区间.csv").open(encoding="utf-8-sig") as file:
            spans = list(csv.reader(file))[1:]
        self.assertEqual(spans[-1][3], "50.0")
        self.assertEqual(list(review(folder))[-1][4], 50.0)

        complete = dict(events, guide_stop=150.0,
                        cues=[(float(t), name) for t, name in PLANS[next(iter(PLANS))]])
        complete_folder = wc.save_record(info, raw, "台架", "test", complete, self.root)
        complete_meta = json.loads((complete_folder / "verified.json").read_text(encoding="utf-8"))
        self.assertEqual(complete_meta.get("quality", {}).get("publishable"), True)
        for abnormal, reason in ((replace(info, state="partial"), "partial"),
                                 (replace(info, drops=1), "drops")):
            abnormal_folder = wc.save_record(abnormal, raw, "台架", "test", {}, self.root)
            abnormal_meta = json.loads((abnormal_folder / "verified.json").read_text(encoding="utf-8"))
            self.assertEqual(abnormal_meta.get("quality", {}).get("publishable"), False)
            self.assertIn(reason, abnormal_meta.get("quality", {}).get("issues", []))

    def test_actual_cues_share_recording_time_origin(self):
        info, raw = record(2999)
        shifted = []
        for row in wc.ROW.iter_unpack(raw):
            values = list(row)
            values[0] += 75000
            shifted.append(wc.ROW.pack(*values))
        raw = b"".join(shifted)
        info = replace(info, crc=f"{zlib.crc32(raw):08x}")
        events = dict(rid=info.rid, guided=True, plan="test", phases=[],
                      cues=[(.5, "自然平视"), (1., "轻度低头")], guide_stop=150.0)
        folder = wc.save_record(info, raw, "台架", "test", events, self.root)
        with (folder / "提示区间.csv").open(encoding="utf-8-sig") as file:
            spans = list(csv.reader(file))[1:]
        self.assertEqual(spans[0][4], "11")
        meta = json.loads((folder / "verified.json").read_text(encoding="utf-8"))
        self.assertEqual(meta.get("quality", {}).get("first_frame_offset_s"), .075)

    def test_guide_close_records_actual_stop(self):
        from wireless_gui import Guide
        guide = Guide.__new__(Guide)
        guide.busy = False
        guide.start = 100.0
        guide.events = {"rid": "deadbeef"}
        guide.win = Mock()
        with patch("wireless_gui.time.monotonic", return_value=150.0), \
                patch("wireless_gui.save_events") as save, \
                patch("wireless_gui.messagebox.askyesno", return_value=True):
            guide.close()
        self.assertEqual(guide.events.get("guide_stop"), 50.0)
        self.assertIsNone(guide.start)
        save.assert_called_once_with(guide.events)
        guide.win.destroy.assert_called_once_with()

    def test_capture_init_errors_propagate(self):
        root = Path(__file__).resolve().parents[1]
        header = (root / "optional/ble_wifi/capture.h").read_text(encoding="utf-8")
        source = (root / "optional/ble_wifi/capture.c").read_text(encoding="utf-8")
        ble = (root / "optional/ble_wifi/ble_wifi.c").read_text(encoding="utf-8")
        self.assertIn("esp_err_t capture_init(", header)
        self.assertIn("esp_err_t capture_init(", source)
        self.assertIn("ESP_RETURN_ON_ERROR(capture_init(pop, advertised_name + 8)", ble)

    def test_zero_frame_recovery_requires_explicit_token_and_new_status(self):
        torn = wc.Status.parse(b"NM1 torn 10203040 0 00000000 0 0 1 1 0")
        empty = replace(torn, state="empty")

        class Fake:
            def __init__(self):
                self.now = torn
                self.writes = []

            async def status(self, command=b"S"):
                if command == b"S":
                    return self.now
                self.writes.append(command)
                return empty

        device = Fake()
        token = "RESET-10203040"
        for bad in (replace(torn, state="fault"), replace(torn, state="partial"),
                    replace(torn, state="saved"), replace(torn, count=1), replace(torn, rid="ffffffff")):
            with self.assertRaises(RuntimeError):
                asyncio.run(wc.reset_torn(device, bad, token))
            device.now = bad
            with self.assertRaises(RuntimeError):
                asyncio.run(wc.reset_torn(device, torn, token))
        device.now = torn
        with self.assertRaises(RuntimeError):
            asyncio.run(wc.reset_torn(device, torn, None))
        with self.assertRaises(RuntimeError):
            asyncio.run(wc.clear_verified(device, torn, torn.rid))
        self.assertEqual(device.writes, [])
        self.assertEqual(asyncio.run(wc.reset_torn(device, torn, token)), empty)
        self.assertEqual(device.writes, [struct.pack("<cI", b"F", 0x10203040)])

    def test_validation_rejects_crc_size_time_and_flags(self):
        info, raw = record(3)
        for bad in (raw[:-1], raw[::-1]):
            with self.assertRaises(ValueError):
                wc.check_record(info, bad)
        for bad in (frame(0) * 3, frame(1) + frame(0) + frame(2), frame(0) + frame(1) + frame(3000),
                    raw[:20] + b"\x02" + raw[21:]):
            with self.assertRaises(ValueError):
                wc.check_record(replace(info, crc=f"{zlib.crc32(bad):08x}"), bad)

    def test_partial_transfer_resumes_only_whole_frames(self):
        info, raw = record(29)
        link = FakeLink(raw)

        def stop(*args):
            raise ConnectionError("simulated disconnect")

        with self.assertRaises(ConnectionError):
            asyncio.run(wc.download(link, info, stop, 8, self.root))
        part = next(self.root.glob("*.part"))
        with part.open("ab") as fp:
            fp.write(b"torn")
        self.assertEqual(asyncio.run(wc.download(link, info, cache=self.root)), raw)
        self.assertEqual(link.requests, [0, 8, 16, 24])
        self.assertFalse(part.exists())

    def test_refuse_clear_without_matching_local_copy(self):
        info, raw = record(23)
        with patch.object(wc, "verified_copy", return_value=None):
            with self.assertRaises(RuntimeError):
                asyncio.run(wc.clear_verified(FakeLink(raw), info, info.rid))
        with self.assertRaises(RuntimeError):
            asyncio.run(wc.clear_verified(FakeLink(raw), info, "00000000"))
        with self.assertRaises(RuntimeError):
            asyncio.run(wc.download(FakeLink(raw), replace(info, state="recording")))


if __name__ == "__main__":
    unittest.main()
