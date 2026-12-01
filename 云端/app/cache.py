import json
import logging
import time
from typing import Any, Optional

import redis

from app.config import settings

logger = logging.getLogger(__name__)

RETRY_INTERVAL_S = 60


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