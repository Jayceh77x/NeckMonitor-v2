"""Production transport checks and credential scopes for the core API."""

from hmac import compare_digest
from ipaddress import ip_address

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from app.config import settings


IOTDA_PUSH_PATH = "/api/v1/iotda/push"
GROUP_OVERVIEW_PATH = "/api/v1/group/overview"


def valid_device_id(value: str) -> bool:
    return 1 <= len(value) <= 64 and value.isprintable() and not any(char.isspace() for char in value)


def loopback(request: Request) -> bool:
    if request.client is None:
        return False
    try:
        return ip_address(request.client.host).is_loopback
    except ValueError:
        return False


def require_device_access(request: Request, device_id: str) -> None:
    if not valid_device_id(device_id):
        raise HTTPException(422, "无效设备 ID")
    if not device_accessible(request, device_id):
        raise HTTPException(403, "无权访问此设备")


def device_accessible(request: Request, device_id: str) -> bool:
    return not settings.production or device_id in getattr(request.state, "device_scope", ())


def require_iotda_callback(request: Request, device_id: str) -> None:
    if not valid_device_id(device_id):
        raise HTTPException(422, "无效设备 ID")
    if settings.production:
        allowed = {item.strip() for item in settings.iotda_allowed_devices.split(",")}
        if not getattr(request.state, "verified_iotda", False) or device_id not in allowed:
            raise HTTPException(403, "无权上报此设备")


def _matches(candidate: str, expected: str) -> bool:
    return len(expected) >= 32 and expected.isascii() and compare_digest(candidate.encode(), expected.encode())


def _denied(status: int, message: str, *, bearer: bool = False):
    headers = {"Cache-Control": "no-store"}
    if bearer:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(status_code=status, content={"detail": message}, headers=headers)


async def protect_api(request: Request, call_next):
    if not settings.production:
        if settings.env.lower() == "dev" and not loopback(request):
            return _denied(403, "Development API requires loopback")
        return await call_next(request)

    path = request.scope["path"]
    if path in ("/review/session", "/review/session/"):
        # The legacy review verifies Basic auth and HTTPS/SSH loopback independently.
        return await call_next(request)
    if path == "/healthz" and loopback(request):
        return await call_next(request)
    if not path.startswith("/api/v1/"):
        return _denied(404, "Not found")
    if request.url.scheme != "https":
        return _denied(403, "HTTPS required")

    path = path.rstrip("/")
    if path == IOTDA_PUSH_PATH:
        supplied = request.headers.get("x-neckmon-iotda-token", "")
        if not _matches(supplied, settings.iotda_callback_token.get_secret_value()):
            return _denied(401, "Authentication required")
        request.state.verified_iotda = True
    else:
        header, _, token = request.headers.get("authorization", "").partition(" ")
        token = token if header.lower() == "bearer" else ""
        if path == GROUP_OVERVIEW_PATH:
            if not _matches(token, settings.api_group_token.get_secret_value()):
                return _denied(401, "Authentication required", bearer=True)
        else:
            request.state.device_scope = frozenset(
                device_id
                for expected, ids in settings.device_tokens().items()
                if _matches(token, expected)
                for device_id in ids
                if valid_device_id(device_id)
            )
            if not request.state.device_scope:
                return _denied(401, "Authentication required", bearer=True)
            if path == "/api/v1/events" and not settings.api_manual_events_enabled:
                return _denied(404, "Not found")

    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response
