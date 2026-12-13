"""Serve the archived capture demo on loopback."""

import argparse
import csv
import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from analysis import ai_advice, timing
from replay import parse_capture


HERE = Path(__file__).resolve().parent
MANIFEST = json.loads((HERE / "recording.json").read_text(encoding="utf-8"))


class DemoHandler(BaseHTTPRequestHandler):
    def send_body(self, status, content_type, payload):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def send_json(self, status, data):
        content = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_body(status, "application/json; charset=utf-8", content)

    def do_GET(self):
        if self.path != "/":
            self.send_json(404, {"error": "找不到页面。"})
            return
        self.send_body(200, "text/html; charset=utf-8", (HERE / "demo.html").read_bytes())

    def do_POST(self):
        if self.path != "/analyze":
            self.send_json(404, {"error": "找不到分析入口。"})
            return
        if self.headers.get_content_type() != "text/csv":
            self.send_json(415, {"error": "请选择原始的 CSV 文件。"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= 256 * 1024:
            self.send_json(413, {"error": "文件为空或超过 256 KB。"})
            return
        content = self.rfile.read(length)
        if hashlib.sha256(content).hexdigest() != MANIFEST["sha256"]["连续动作.csv"]:
            self.send_json(422, {"error": "文件和登记的本次录制不一致，请选择原始「连续动作.csv」。"})
            return

        try:
            _, frames, clocks, _ = parse_capture(content)
            result = timing(frames, clocks, MANIFEST["anchor_lines"])
        except (ValueError, csv.Error):
            self.send_json(422, {"error": "采集数据格式有误。"})
            return

        spans = []
        for segment in MANIFEST["segments"]:
            index = segment["first_line"] - 2
            spans.append({
                "prompt": segment["prompt"],
                "start_s": result["points"][index]["t"],
            })
        self.send_json(200, {
            "source": "archived_usb_capture",
            "frames": len(frames),
            "analysis": result,
            "prompts": spans,
            "advice": ai_advice(result) if self.headers.get("X-Request-Advice") == "1"
            else {"status": "not_requested"},
        })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8790)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), DemoHandler) as server:
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
