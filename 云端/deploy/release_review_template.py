"""Release only the synthetic evidence HTML on the already deployed review page."""

import hashlib
import json
import re
import shlex
import subprocess
from pathlib import Path


HOST = "root@115.175.44.10"
BEFORE = "6df5b16da64704ff5f17aeb7d238879cd0c87a4b5f56d475dbf731bb4bb1f48f"
ARGS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5"]
TEMPLATE = Path(__file__).resolve().parents[1] / "app/api/session_review.html"
REMOTE = r"""
import hashlib, json, os, shutil, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

root = Path("/opt/neckmon")
dest = root / "app/api/session_review.html"
stage, previous, target = sys.argv[1:]
candidate = Path(stage) / dest.name

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def check(path, headers=None):
    try:
        request = Request("http://127.0.0.1:8080" + path, headers=headers or {})
        with urlopen(request, timeout=3) as response:
            return response.status, response.headers, response.read(512000)
    except HTTPError as exc:
        return exc.code, exc.headers, b""

def sanity():
    status, headers, _ = check("/review/session", {"Host": "115.175.44.10:8080"})
    assert status == 404 and "WWW-Authenticate" not in headers
    assert check("/review/session")[0] == 401
    assert check("/docs")[0] == 200
    status, _, schema = check("/openapi.json")
    assert status == 200 and "/review/session" not in json.loads(schema)["paths"]

assert digest(candidate) == target
old = digest(dest)
if old not in (previous, target):
    raise SystemExit("Live template differs from authorized release baseline")
sanity()
backup = None
if old == previous:
    backup = root / (".review-template-backup-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    backup.mkdir(mode=0o700)
    shutil.copy2(dest, backup / dest.name)
    try:
        os.chmod(candidate, dest.stat().st_mode & 0o777)
        os.replace(candidate, dest)
        assert digest(dest) == target
        sanity()
    except BaseException:
        restored = backup / "restored-template"
        shutil.copy2(backup / dest.name, restored)
        os.replace(restored, dest)
        sanity()
        raise
print(json.dumps({
    "template": str(dest), "sha256": target,
    "backup": str(backup) if backup else None,
    "status": "already_current" if old == target else "released",
    "loopback_host_simulation": {"http": 404, "auth_challenge": False},
    "public": "not_tested", "loopback_auth": 401,
    "swagger": 200, "restart": False,
}))
try:
    candidate.unlink(missing_ok=True)
    Path(stage).rmdir()
except OSError:
    pass
"""


def main():
    source = TEMPLATE.read_bytes()
    if b'id="deepseek-evidence"' not in source:
        raise SystemExit("Synthetic evidence marker missing")
    checksum = hashlib.sha256(source).hexdigest()
    stage = subprocess.run(
        ["ssh", *ARGS, HOST, "umask 077 && mktemp -d /opt/neckmon/.review-template-stage-XXXXXXXX"],
        check=True, capture_output=True, text=True, timeout=15,
    ).stdout.strip()
    if not re.fullmatch(r"/opt/neckmon/\.review-template-stage-[A-Za-z0-9]{8}", stage):
        raise SystemExit("Unexpected deployment staging path")
    subprocess.run(["scp", *ARGS, str(TEMPLATE), f"{HOST}:{stage}/"], check=True, timeout=25)
    command = "python3 - " + " ".join(map(shlex.quote, (stage, BEFORE, checksum)))
    subprocess.run(["ssh", *ARGS, HOST, command], input=REMOTE.encode(), check=True, timeout=30)


if __name__ == "__main__":
    main()
