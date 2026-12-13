import io
import json
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.error import URLError
from urllib.request import Request, urlopen

from analysis import ai_advice, timing
from app.services.deepseek_advice import DEEPSEEK_URL


def capture(offsets):
    frames = [
        {"calibrated": 1, "angle_valid": roll is not None, "roll_rel_deg": roll, "pitch_rel_deg": 0}
        for roll in offsets
    ]
    return frames, [index * 50_000 for index in range(len(frames))]


class TimingTests(unittest.TestCase):
    def test_causal_prefix_and_confirmation(self):
        frames, clocks = capture([90] * 20 + [60] * 100)
        full = timing(frames, clocks, [2, 21])
        self.assertEqual(full["points"][:90], timing(frames[:90], clocks[:90], [2, 21])["points"])
        candidate = next(point for point in full["points"] if point["state"] == "candidate")
        observed = next(point for point in full["points"] if point["state"] == "observed")
        self.assertAlmostEqual(observed["t"] - candidate["t"], 2)
        self.assertEqual(observed["continuous"], 2)

    def test_gap_and_invalid_angles_reset_qualification(self):
        frames, clocks = capture([90] * 20 + [60] * 160)
        frames[100]["angle_valid"] = 0
        clocks[150:] = [ts + 100_000 for ts in clocks[150:]]
        points = timing(frames, clocks, [2, 21])["points"]
        self.assertEqual(points[99]["state"], "observed")
        self.assertEqual(points[100]["state"], "unknown")
        self.assertEqual(points[101]["state"], "unknown")
        self.assertEqual(points[150]["state"], "unknown")
        self.assertIsNone(points[171]["continuous"])

    def test_observation_line_exact_boundary_and_recovery(self):
        frames, clocks = capture([90] * 20 + [60] * 720 + [90] * 40)
        result = timing(frames, clocks, [2, 21])
        self.assertTrue(result["observation_line_met"])
        first = next(point for point in result["points"] if point["observation_line_met"])
        self.assertEqual(first["continuous"], 30)
        self.assertEqual(result["points"][-1]["state"], "below_threshold")
        self.assertIsNone(result["points"][-1]["continuous"])

    def test_invalid_anchor_disables_angle_judgment(self):
        frames, clocks = capture([90, None] + [60] * 85)
        result = timing(frames, clocks, [2, 3])
        self.assertIsNone(result["anchor_roll_deg"])
        self.assertTrue(all(p["state"] == "unknown" for p in result["points"]))


class AdviceTests(unittest.TestCase):
    data = {
        "longest_conditional_s": 19.5,
        "observation_line_met": False,
        "points": [{"must_not_send": True}],
    }
    config = {
        "POSTURE_AI_MODE": "deepseek",
        "DEEPSEEK_API_KEY": "test-only",
    }

    def test_provider_receives_aggregate_and_returns_allowed_advice(self):
        received = {}
        response_data = self.response({"action": "check_wear"}).getvalue()

        class StubHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                received["path"] = self.path
                received["authorization"] = self.headers["Authorization"]
                received["content_type"] = self.headers["Content-Type"]
                received["data"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(response_data)

            def log_message(self, *_args):
                pass

        with HTTPServer(("127.0.0.1", 0), StubHandler) as stub:
            stub.timeout = 5
            thread = Thread(target=stub.handle_request)
            thread.start()

            def respond(request, timeout):
                self.assertEqual(request.full_url, DEEPSEEK_URL)
                self.assertEqual(timeout, 8)
                return urlopen(Request(
                    f"http://127.0.0.1:{stub.server_port}/chat/completions",
                    data=request.data, headers=dict(request.header_items()), method=request.get_method(),
                ), timeout=timeout)

            try:
                result = ai_advice(self.data, self.config, respond)
            finally:
                thread.join()

        self.assertEqual(received["path"], "/chat/completions")
        self.assertEqual(received["authorization"], "Bearer test-only")
        self.assertEqual(received["content_type"], "application/json")
        data = received["data"]
        self.assertEqual(data["model"], "deepseek-flash")
        self.assertEqual(data["response_format"], {"type": "json_object"})
        self.assertEqual(data["thinking"], {"type": "disabled"})
        self.assertEqual(json.loads(data["messages"][1]["content"]), {
            "longest_conditional_s": 19.5,
            "observation_line_met": False,
            "wear_state_known": False,
        })
        self.assertEqual(result["status"], "deepseek")
        self.assertNotIn("19.5", result["text"])
        self.assertEqual(self.data["longest_conditional_s"], 19.5)

    def test_wrong_schema_cannot_override_rule_results(self):
        result = ai_advice(
            self.data, self.config,
            lambda *_args, **_kwargs: self.response({"action": "check_wear", "continuous": 999}),
        )
        self.assertEqual(result, {"status": "request_failed"})

    def test_invalid_model_disabled_unconfigured_and_mock(self):
        config = {**self.config, "DEEPSEEK_MODEL": "wrong-model"}
        self.assertEqual(ai_advice(self.data, config), {"status": "configuration_error"})
        self.assertEqual(ai_advice(self.data, {"POSTURE_AI_MODE": "deepseek"}), {"status": "not_configured"})
        self.assertEqual(ai_advice(self.data, {}), {"status": "disabled"})
        self.assertEqual(ai_advice(self.data, {"POSTURE_AI_MODE": "mock"})["status"], "mock")

    def test_configured_model_and_timeout(self):
        def respond(request, timeout):
            self.assertEqual(json.loads(request.data)["model"], "deepseek-v4-pro")
            raise URLError(TimeoutError())

        config = {**self.config, "DEEPSEEK_MODEL": "deepseek-v4-pro"}
        self.assertEqual(ai_advice(self.data, config, respond), {"status": "timeout"})

    @staticmethod
    def response(message):
        return io.BytesIO(json.dumps({
            "choices": [{"message": {"content": json.dumps(message)}}],
        }).encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
