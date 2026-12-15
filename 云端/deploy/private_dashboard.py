"""ECS private dashboard with isolated AI jobs and read-only source sync."""
import asyncio
import io
import json
import logging
import os
import sqlite3
from base64 import b64decode
from contextlib import asynccontextmanager, closing, suppress
from hmac import compare_digest
from pathlib import Path
from time import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request as URLRequest, build_opener

import pymysql
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from app.local_ai import make_app
from app.services.deepseek_advice import NoRedirect, choose_advice
from app.services.local_ai import LocalAI

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("STATE_DIRECTORY", ROOT / "state"))
CREDENTIALS = Path(os.environ["CREDENTIALS_DIRECTORY"])
DEVICE = os.environ["NECKMON_DASHBOARD_DEVICE"]
SOURCE = STATE / "events.sqlite3"
LOG = logging.getLogger("uvicorn.error")
COLS = ("id", "device_id", "session_id", "ts", "posture_class", "bad_duration_s", "pitch",
        "roll", "motion_var", "battery", "fw_ver", "trigger_type", "created_at")
CHALLENGE = {"WWW-Authenticate": 'Basic realm="Session review"', "Cache-Control": "no-store", "X-Neckmon-Service": "production-dashboard"}
HOSTS = {"127.0.0.1:8804", "localhost:8804", "127.0.0.1:8081", "localhost:8081"}


def sync():
    credentials = json.loads((CREDENTIALS / "mysql.json").read_text())
    names = ",".join(COLS)
    with closing(sqlite3.connect(SOURCE)) as snapshot, snapshot:
        snapshot.execute("""CREATE TABLE IF NOT EXISTS posture_event (
            id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, session_id TEXT, ts INTEGER NOT NULL,
            posture_class INTEGER, bad_duration_s INTEGER NOT NULL, pitch INTEGER NOT NULL,
            roll INTEGER NOT NULL, motion_var INTEGER NOT NULL, battery INTEGER NOT NULL,
            fw_ver TEXT, trigger_type INTEGER NOT NULL, created_at TEXT NOT NULL
        )""")
        snapshot.execute("CREATE UNIQUE INDEX IF NOT EXISTS event_device_ts ON posture_event(device_id, ts)")
        current = snapshot.execute("SELECT MAX(id) FROM posture_event").fetchone()[0]
        cursor = max(0, (current or 0) - 2000)
        cutoff = int(time()) - 90 * 86400
        with closing(pymysql.connect(host="127.0.0.1", database=os.environ.get("NECKMON_MYSQL_DATABASE", "neckmon"), connect_timeout=4,
                                     read_timeout=5, user=credentials["user"], password=credentials["password"])) as remote, remote.cursor() as query:
            while True:
                query.execute(
                    f"SELECT {names} FROM posture_event WHERE device_id=%s AND id>%s "
                    "AND ts>=%s ORDER BY id LIMIT 1000",
                    (DEVICE, cursor, cutoff),
                )
                rows = query.fetchall()
                if not rows:
                    break
                assignments = ",".join(f"{field}=excluded.{field}" for field in COLS if field != "id")
                placeholders = ",".join("?" for _ in COLS)
                snapshot.executemany(
                    f"INSERT INTO posture_event ({names}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {assignments}",
                    rows,
                )
                cursor = rows[-1][0]


def observed_model(summary, actions, *, key, model):
    receipt = {"model": model, "http_status": None, "usage": {}}

    def observed_open(request, timeout):
        try:
            with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
                receipt["http_status"] = response.status
                raw = response.read(128 * 1024)
        except HTTPError as error:
            receipt["http_status"] = error.code
            raise
        payload = json.loads(raw)
        usage = payload.get("usage") or {}
        receipt["usage"] = {name: usage[name] for name in ("prompt_tokens", "completion_tokens", "total_tokens")
                            if type(usage.get(name)) is int}
        return io.BytesIO(raw)

    minimum = {field: summary[field] for field in ("kind", "wear_s", "bad_s", "event_count")}
    result = choose_advice(minimum, actions, key=key, model=model, open_response=observed_open)
    receipt["outcome"] = result["status"]
    LOG.info("DeepSeek receipt %s", json.dumps(receipt, ensure_ascii=True))
    return result


model_credential = CREDENTIALS / "deepseek"
if model_credential.is_file():
    os.environ["LOCAL_AI_DEEPSEEK_KEY"] = model_credential.read_text().strip()
REVIEW_PASSWORD = (CREDENTIALS / "review").read_bytes().rstrip(b"\r\n")
if not REVIEW_PASSWORD:
    raise RuntimeError("Review password is required")
sync()
service = LocalAI(
    SOURCE, STATE / "results.sqlite3", "deepseek" if model_credential.is_file() else "off", {DEVICE},
    os.environ.get("NECKMON_VERIFIED_FIRMWARE", ""), model=observed_model,
    automatic_model=model_credential.is_file() and os.environ.get("NECKMON_AUTOMATIC_MODEL") == "1",
    automatic_after_ts=int(time()) + 1,
)
inner = make_app(service, schedule=True, allowed_origins={f"http://{host}" for host in HOSTS})


@asynccontextmanager
async def lifespan(app):
    async def refresh():
        while True:
            await asyncio.sleep(15)
            try:
                await asyncio.to_thread(sync)
            except (OSError, sqlite3.Error, pymysql.MySQLError) as error:
                LOG.warning("Source refresh failed: %s", type(error).__name__)

    async with inner.router.lifespan_context(inner):
        task = asyncio.create_task(refresh())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def protected(request: Request, call_next):
    host = request.headers.get("host")
    if host not in HOSTS or request.client is None or request.client.host != "127.0.0.1":
        return Response(status_code=404)
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    try:
        user, sep, candidate = b64decode(value, validate=True).partition(b":")
    except ValueError:
        return Response(status_code=401, headers=CHALLENGE)
    if not (scheme.lower() == "basic" and sep and compare_digest(user, b"review")
            and compare_digest(candidate, REVIEW_PASSWORD)):
        return Response(status_code=401, headers=CHALLENGE)
    if request.method == "POST" and request.headers.get("origin") != "http://" + host:
        return Response(status_code=403)
    if request.method not in {"GET", "HEAD", "POST"}:
        return Response(status_code=405)
    path = request.url.path
    if path.startswith("/review/dashboard/api") and not allowed_api(request.method, path):
        return Response(status_code=404)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def allowed_api(method, path):
    api = "/review/dashboard/api"
    ai = f"{api}/local/ai/{DEVICE}"
    if method == "POST":
        return path == f"{ai}/analyze"
    return path in {
        f"{ai}/reports", f"{ai}/baseline", f"{api}/v1/report/daily", f"{api}/v1/report/trend",
        f"{api}/v1/device/{DEVICE}/status", f"{api}/v1/group/overview",
    }


@app.get("/review/session", include_in_schema=False)
def existing_evidence(request: Request):
    if set(request.query_params.getlist("device")) - {DEVICE}:
        return Response(status_code=404)
    query = urlencode([(k, v) for k, v in request.query_params.multi_items() if k != "device"] + [("device", DEVICE)])
    target = "http://127.0.0.1:8080/review/session" + ("?" + query if query else "")
    headers = {"Authorization": request.headers["authorization"]}
    try:
        with build_opener(NoRedirect()).open(URLRequest(target, headers=headers), timeout=5) as reply:
            body = reply.read(750_001)
            if len(body) > 750_000:
                return Response(content="Upstream evidence exceeds 750000 bytes", status_code=502)
            return Response(content=body, status_code=reply.status, headers={
                name: reply.headers[name] for name in ("Content-Type", "Content-Security-Policy")
                if name in reply.headers
            })
    except HTTPError as error:
        return Response(status_code=error.code)
    except URLError:
        return Response(status_code=502)


app.mount("/review/dashboard", inner)
inner.mount("/", StaticFiles(directory=ROOT / "dashboard", html=True))
