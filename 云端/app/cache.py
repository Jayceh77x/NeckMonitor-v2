import json
import logging
import time
from typing import Any, Optional

import redis

from app.config import settings

logger = logging.getLogger(__name__)

RETRY_INTERVAL_S = 60

_ACK_QUEUE_HEAD = """
if redis.call('LINDEX', KEYS[1], 0) == ARGV[1] then
    redis.call('LPOP', KEYS[1])
    return 1
end
return 0
"""

_UPDATE_DEVICE_STATE = """
local ts = tonumber(ARGV[1])
local online_ts = tonumber(redis.call('GET', KEYS[1])) or -1
if ts > online_ts then
    redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
end
local session_ts = tonumber(redis.call('HGET', KEYS[2], 'latest_ts')) or -1
if ARGV[3] == 'baseline' or ts <= session_ts then
    return 1
end
if ARGV[3] == 'closed' then
    redis.call('HDEL', KEYS[2], 'session_id', 'bad_duration_s', 'started_at')
else
    redis.call('HSET', KEYS[2], 'session_id', ARGV[4],
        'bad_duration_s', ARGV[5], 'started_at', ARGV[6])
end
redis.call('HSET', KEYS[2], 'latest_ts', ARGV[1])
redis.call('EXPIRE', KEYS[2], ARGV[7])
return 1
"""


def _redacted_url(url: str) -> str:
    """日志里只保留 scheme/host/port/path，绝不输出 userinfo（密码）。"""
    try:
        from urllib.parse import urlsplit, urlunsplit

        parts = urlsplit(url)
        netloc = parts.hostname or ""
        if parts.port:
            netloc += f":{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except Exception:
        return "<redis-url>"


class RedisCompat:
    def __init__(self, url: str):
        self._url = url
        self._client: Optional[redis.Redis] = None
        self._ok = False
        self._last_try = 0.0
        self._connect()

    def _connect(self) -> None:
        self._last_try = time.time()
        try:
            client = redis.Redis.from_url(
                self._url,
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            client.ping()
            self._client = client
            self._ok = True
            logger.info("Redis 已连接: %s", _redacted_url(self._url))
        except Exception as exc:
            self._client = None
            self._ok = False
            logger.warning("Redis 连接失败，缓存/去重/队列降级为 no-op，业务继续走 MySQL: %s", exc)

    def available(self) -> bool:
        if self._ok:
            return True
        if time.time() - self._last_try >= RETRY_INTERVAL_S:
            self._connect()
        return self._ok

    def _run(self, fn, default=None):
        if not self.available():
            return default
        try:
            return fn(self._client)
        except Exception as exc:
            self._ok = False
            logger.debug("Redis 操作失败，本次降级为 no-op: %s", exc)
            return default

    def get(self, key: str) -> Optional[str]:
        return self._run(lambda c: c.get(key))

    def set(self, key: str, value: str, ttl: int) -> bool:
        return bool(self._run(lambda c: c.set(key, value, ex=ttl), default=False))

    def set_nx(self, key: str, ttl: int) -> Optional[bool]:
        return self._run(lambda c: bool(c.set(key, "1", ex=ttl, nx=True)))

    def delete(self, key: str) -> bool:
        return bool(self._run(lambda c: c.delete(key), default=False))

    def delete_pattern(self, pattern: str) -> int:
        def _op(c):
            n = 0
            for key in c.scan_iter(match=pattern, count=100):
                c.delete(key)
                n += 1
            return n

        return self._run(_op, default=0) or 0

    def hset(self, key: str, mapping: dict) -> bool:
        return bool(self._run(lambda c: c.hset(key, mapping=mapping), default=False))

    def hget_all(self, key: str) -> dict:
        return self._run(lambda c: c.hgetall(key), default={}) or {}

    def hincrby(self, key: str, field: str, amount: int = 1) -> int:
        return self._run(lambda c: c.hincrby(key, field, amount), default=0) or 0

    def expire(self, key: str, ttl: int) -> bool:
        return bool(self._run(lambda c: c.expire(key, ttl), default=False))

    def rpush(self, key: str, value: str) -> bool:
        return bool(self._run(lambda c: c.rpush(key, value), default=False))

    def lpop(self, key: str) -> Optional[str]:
        return self._run(lambda c: c.lpop(key))

    def queue_head(self, key: str) -> Optional[bytes]:
        # Preserve malformed legacy bytes for quarantine; the general cache decodes text.
        return self._run(lambda c: c.execute_command("LINDEX", key, 0, NEVER_DECODE=True))

    def ack_queue_head(self, key: str, raw: bytes) -> bool:
        return bool(self._run(lambda c: c.eval(_ACK_QUEUE_HEAD, 1, key, raw), default=False))

    def update_device_state(
        self, device_id: str, ts: int, online_ttl: int, session_ttl: int,
        session_mode: str, session_id: str, bad_s: int, started_at: str,
    ) -> bool:
        return bool(self._run(lambda c: c.eval(
            _UPDATE_DEVICE_STATE, 2, f"dev:online:{device_id}", f"sess:cur:{device_id}",
            ts, online_ttl, session_mode, session_id, bad_s, started_at, session_ttl,
        ), default=False))

    def get_json(self, key: str) -> Any:
        raw = self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return None

    def set_json(self, key: str, value: Any, ttl: int) -> bool:
        return self.set(key, json.dumps(value, ensure_ascii=False), ttl)

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass


_client: Optional[RedisCompat] = None


def get_redis() -> RedisCompat:
    global _client
    if _client is None:
        _client = RedisCompat(settings.redis_url)
    return _client
