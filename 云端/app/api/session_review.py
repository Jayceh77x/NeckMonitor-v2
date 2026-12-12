"""Read-only, access-controlled HTML view over existing event records."""

from base64 import b64decode
from datetime import datetime, timezone
from hmac import compare_digest
from html import escape
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app.config import settings
from app.db import SessionLocal
from app.services.window_review import (
    CST, MAX_MINUTES, MAX_ROWS, allowed_devices, digest_window, parse_time, query_events, read_evidence,
)


router = APIRouter(include_in_schema=False)
PAGE = Path(__file__).with_name("session_review.html")
CLASSES = {0: "正常", 1: "轻度低头", 2: "重度低头", 3: "非佩戴"}
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
}


def page_response(content, status=200, *, challenge=False):
    headers = dict(HEADERS)
    if challenge:
        headers["WWW-Authenticate"] = 'Basic realm="Session review"'
    return HTMLResponse(content, status_code=status, headers=headers)


def local_or_https(request):
    # Uvicorn derives these ASGI attributes from the transport. Any trusted
    # proxy configuration belongs to the deployment, never this handler.
    return request.url.scheme == "https" or (
        request.url.hostname in LOOPBACK and request.client is not None and request.client.host in LOOPBACK
    )


def authenticated(request, password):
    scheme, separator, token = request.headers.get("authorization", "").partition(" ")
    if not separator or scheme.lower() != "basic":
        return False
    try:
        username, colon, candidate = b64decode(token, validate=True).partition(b":")
    except ValueError:
        return False
    return bool(colon) and (
        compare_digest(username, b"review") & compare_digest(candidate, password.encode())
    )


def format_time(ts):
    return datetime.fromtimestamp(ts, tz=CST).strftime("%Y-%m-%d %H:%M:%S")


def chart(events, start, end, column, title):
    points = [(event.ts, getattr(event, column) / 100) for event in events if event.trigger != 3]
    if not points:
        return ""
    lo = min(value for _, value in points)
    hi = max(value for _, value in points)
    if lo == hi:
        lo, hi = lo - 1, hi + 1
    dots = "".join(
        f'<i style="left:{100 * (ts - start) / (end - start):.4f}%;'
        f'top:{100 * (hi - angle) / (hi - lo):.4f}%" '
        f'title="{format_time(ts)} · {angle:.2f}°"></i>'
        for ts, angle in points
    )
    return (
        f'<figure><figcaption>{title} <span>{lo:.2f}° ～ {hi:.2f}°</span></figcaption>'
        f'<div class="dots" aria-hidden="true">{dots}</div>'
        f'<div class="axis"><span>{format_time(start)}</span><span>{format_time(end)}</span></div></figure>'
    )


def table_row(event):
    baseline = event.trigger == 3
    posture = "基线上报" if baseline else CLASSES.get(event.posture_class, "未知")
    created_at = event.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    values = [
        format_time(event.ts), str(event.ts), created_at.astimezone(CST).strftime("%Y-%m-%d %H:%M:%S"),
        posture, "—" if baseline else f"{event.pitch / 100:.2f}",
        "—" if baseline else f"{event.roll / 100:.2f}",
        "—" if baseline else str(event.motion_var),
        "—" if baseline else str(event.bad_duration_s),
        event.fw_ver or "—",
    ]
    return "<tr>" + "".join(f"<td>{escape(value)}</td>" for value in values) + "</tr>"


def render_results(events, start, end):
    if not events:
        return '<p role="status">这个时段没有已存上报。</p>'
    valid = [event for event in events if event.trigger != 3 and event.posture_class in (0, 1, 2)]
    increment = sum(min(event.bad_duration_s, 60) for event in valid if event.posture_class in (1, 2))
    columns = (
        "设备上报（北京时间）", "Unix 秒", "入库（北京时间）", "上报类别", "俯仰 °", "横滚 °",
        "运动方差字段", "本次不良秒数", "固件版本",
    )
    bench = (
        '<p role="note">含 bench 固件记录。联调版可能上报固定姿态类和不良时长，'
        '核对固件版本后再解释读数。</p>'
        if any("bench" in (event.fw_ver or "").lower() for event in events) else ""
    )
    return (
        f'<p role="status">已存上报 <strong>{len(events)} 条</strong> · 合格上报 <strong>{len(valid)} 条</strong>'
        f' · 合格上报的不良增量和 <strong>{increment if valid else "—"}{" 秒" if valid else ""}</strong></p>'
        + bench
        + chart(events, start, end, "pitch", "俯仰角上报点")
        + chart(events, start, end, "roll", "横滚角上报点")
        + '<div class="table" tabindex="0" aria-label="上报记录，可横向滚动"><table><thead><tr>'
        + "".join(f"<th scope='col'>{column}</th>" for column in columns)
        + "</tr></thead><tbody>" + "".join(map(table_row, events)) + "</tbody></table></div>"
    )


@router.get("/review/session", response_class=HTMLResponse)
def review_session(request: Request):
    devices = allowed_devices()
    if not settings.session_review_enabled or not devices or not local_or_https(request):
        return page_response("Not found", 404)
    password = settings.session_review_password.get_secret_value()
    if not password:
        return page_response("Not found", 404)
    if not authenticated(request, password):
        return page_response("Authentication required", 401, challenge=True)

    device = request.query_params.get("device", devices[0])
    start_text = request.query_params.get("start", "")
    end_text = request.query_params.get("end", "")
    if device not in devices:
        return page_response("Not found", 404)

    status = 200
    result = ""
    if start_text or end_text:
        try:
            start, end = parse_time(start_text), parse_time(end_text)
            if not 0 < end - start <= MAX_MINUTES * 60:
                raise ValueError("Invalid time range")
        except ValueError:
            status = 422
            result = '<p role="alert">请输入完整的北京时间，结束须晚于开始，时间跨度最多 30 分钟。</p>'
        else:
            with SessionLocal() as db:
                events = query_events(db, device, start, end)
            if len(events) > MAX_ROWS:
                status = 422
                result = '<p role="alert">上报超过 240 条，请缩短时间范围后重新查询。</p>'
            else:
                result = render_results(events, start, end)
                evidence = read_evidence(digest_window(device, start, end, events))
                if events and evidence:
                    summary, advice = evidence
                    message = (
                        "DeepSeek 建议：" + advice["text"] if advice["status"] == "deepseek" else "模型建议暂不可用。"
                    )
                    result += (
                        '<section class="evidence"><h2>当前查询窗口的建议</h2>'
                        '<p>来源为操作员核验的上报窗口。'
                        f'契约不良增量和 {summary["bad_increment_s"]} 秒。</p>'
                        f'<p>{escape(message)}</p></section>'
                    )
                elif events and settings.session_review_evidence_dir:
                    result += '<p>当前查询窗口没有匹配的模型证据。</p>'

    options = "".join(
        f'<option value="{escape(item)}"{" selected" if item == device else ""}>{escape(item)}</option>'
        for item in devices
    )
    template = PAGE.read_text(encoding="utf-8")
    # Substitute only into the original template so data cannot become a new placeholder.
    sections = template.split("<!-- FORM -->")
    form = (
        f'<form method="get"><label>设备<select name="device">{options}</select></label>'
        f'<label>开始<input type="datetime-local" name="start" step="1" required value="{escape(start_text)}"></label>'
        f'<label>结束<input type="datetime-local" name="end" step="1" required value="{escape(end_text)}"></label>'
        '<button>查询上报</button></form>'
    )
    return page_response(sections[0] + form + result + sections[1], status)
