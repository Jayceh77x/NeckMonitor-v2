"""Run one explicit, synthetic-only evidence probe from the existing ECS."""

import argparse
import json
import re
import shlex
import subprocess
from pathlib import Path


CLOUD = Path(__file__).resolve().parents[1]
HOST = "root@115.175.44.10"
PROBE = r"""
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.request import ProxyHandler

actions = {
    "check_screen": "把常用屏幕调到接近平视的位置，减少反复低头。",
    "vary_posture": "工作间隙换个姿势，短暂起身活动。",
    "keep_habit": "维持便于平视的坐姿，注意定时活动。",
}
summary = {"monitored_seconds": 60, "bad_posture_seconds": 15}
status = None
opener = build_opener(ProxyHandler({}), NoRedirect())

def official(request, timeout):
    global status
    try:
        response = opener.open(request, timeout=timeout)
    except HTTPError as exc:
        status = exc.code
        raise
    status = response.status
    return response

def simulated_timeout(*args, **kwargs):
    raise TimeoutError("fixture injected before any network I/O")

success = choose_advice(summary, actions, key=KEY, open_response=official)
failure = choose_advice(summary, actions, key=KEY, open_response=simulated_timeout)
print(json.dumps({
    "source": "synthetic_example",
    "execution": "ecs_one_shot",
    "at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "model": "deepseek-flash",
    "summary": summary,
    "official": {"http_status": status, **success},
    "failure": {"scenario": "injected_timeout", "network_call": False, **failure},
}, ensure_ascii=False))
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    values = re.findall(
        rb"(?m)^DEEPSEEK_API_KEY=(sk-[A-Za-z0-9_-]+)[ \t]*(?=\r?$)", (CLOUD / ".env").read_bytes(),
    )
    if len(values) != 1:
        parser.exit(1, "One configured DeepSeek key is required.\n")
    adapter = (CLOUD / "app/services/deepseek_advice.py").read_text(encoding="utf-8")
    bootstrap = 'import json,sys; x=json.load(sys.stdin); exec(x["code"], {"KEY": x["key"]})'
    data = json.dumps({"key": values[0].decode("ascii"), "code": adapter + "\n" + PROBE})
    result = subprocess.run(
        [
            "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5",
            HOST, "python3 -c " + shlex.quote(bootstrap),
        ],
        input=data.encode(), capture_output=True, timeout=25, check=False,
    )
    if result.returncode:
        parser.exit(1, "ECS probe failed before a sanitized report was available.\n")
    report = json.loads(result.stdout)
    if report["official"]["http_status"] != 200 or report["official"]["status"] != "deepseek":
        parser.exit(1, f"Official probe failed with reported status {report['official']['status']}.\n")
    if report["failure"] != {"scenario": "injected_timeout", "network_call": False, "status": "timeout"}:
        parser.exit(1, "Local failure fixture did not produce the expected status.\n")
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("ECS official DeepSeek HTTP 200 and injected-timeout fallback verified.")


if __name__ == "__main__":
    main()
