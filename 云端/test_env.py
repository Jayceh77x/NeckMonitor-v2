"""测试环境兼容层。

install_loopback_fallback：CodeArts 沙箱禁止 loopback 时，asyncio 自管道无法建立。
仅在 socketpair 不可用时启用：改用无自管道 + 10ms 轮询的 Proactor 事件循环，
让 TestClient 仍能在无网络沙箱内驱动 ASGI 应用。正常机器不改变默认行为。

setup_real_stack：smoke_test / contract_test 的 --real 档共用。
显式指定独立的测试库，禁止清空共享 Redis。
"""
import asyncio
import os
import socket
import sys
from pathlib import Path


_STARTUP_REDIS_URL = os.environ.get("REDIS_URL", "")


def _connect_mysql(url):
    """本机 127.0.0.1 存在秒级 WinError 10051 抖动，连不上时重试 5 次、共约 8 秒。"""
    import time as _time

    import pymysql

    last = None
    for attempt in range(5):
        try:
            return pymysql.connect(
                host=url.host, port=url.port or 3306, user=url.username, password=url.password,
                connect_timeout=5,
            )
        except Exception as exc:
            last = exc
            if attempt < 4:
                _time.sleep(2)
    raise last


def _reset_tables(url) -> None:
    """清空测试库所有表。

    三个必须遵守的点（都踩过）：
    1. 连上后必须 USE 选中库，否则 TRUNCATE 报 No database selected；
    2. 清表期间关闭外键检查，否则 TRUNCATE app_user 会因 device_ibfk_1 被拒；
    3. 只忽略 1146（首次建库表不存在），其他异常一律抛出，不许静默吞。
    """
    import pymysql

    conn = _connect_mysql(url)
    try:
        with conn.cursor() as c:
            c.execute(f"CREATE DATABASE IF NOT EXISTS `{url.database}` DEFAULT CHARACTER SET utf8mb4")
            c.execute(f"USE `{url.database}`")
            c.execute("SET FOREIGN_KEY_CHECKS = 0")
            try:
                for table in ("posture_event", "daily_stat", "advice", "device", "app_user"):
                    try:
                        c.execute(f"TRUNCATE TABLE `{table}`")
                    except pymysql.err.ProgrammingError as exc:
                        if exc.args and exc.args[0] == 1146:
                            continue
                        raise
            finally:
                c.execute("SET FOREIGN_KEY_CHECKS = 1")
        conn.commit()
    finally:
        conn.close()


def isolate_runtime():
    import tempfile
    directory = tempfile.TemporaryDirectory(prefix="neck-test-")
    root = Path(directory.name)
    os.environ.update(
        EVENT_SPOOL_PATH=str(root / "events.jsonl"), QUEUE_REPLAY_INTERVAL_S="0",
        DATABASE_URL="sqlite:///" + (root / "test.db").as_posix(),
        REDIS_URL="redis://127.0.0.1:1/0", ENV="test", POSTURE_AI_MODE="off",
        DEEPSEEK_API_KEY="", SESSION_REVIEW_ENABLED="false",
    )
    return directory


def setup_real_stack() -> bool:
    if "--real" not in sys.argv:
        return False
    import re
    import redis
    from dotenv import dotenv_values
    from sqlalchemy.engine import make_url
    from urllib.parse import urlsplit

    mysql = os.environ.get("TEST_DATABASE_URL", "")
    redis_url = os.environ.get("TEST_REDIS_URL", "")
    target = urlsplit(redis_url)
    if not mysql or target.scheme not in ("redis", "rediss") or target.query or not re.fullmatch(r"/[1-9][0-9]*", target.path):
        raise SystemExit("需指定 TEST_DATABASE_URL 和独立空 TEST_REDIS_URL（显式非零库）")

    def endpoint(url):
        parsed = urlsplit(url)
        host = parsed.hostname
        if host in {"localhost", "127.0.0.1", "::1"}:
            host = "loopback"
        from urllib.parse import parse_qs
        query = parse_qs(parsed.query)
        database = query.get("db", [parsed.path.lstrip("/") or "0"])[-1]
        return host, parsed.port or 6379, int(database)

    production_url = dotenv_values(Path(__file__).with_name(".env")).get("REDIS_URL")
    if any(endpoint(redis_url) == endpoint(value) for value in (_STARTUP_REDIS_URL, production_url) if value):
        raise SystemExit("TEST_REDIS_URL 指向现有应用库，请使用独立测试库")
    url = make_url(mysql)
    if url.get_backend_name() != "mysql" or not re.fullmatch(r"[a-zA-Z0-9_]+_test", url.database or ""):
        raise SystemExit("只允许重置 MySQL *_test 测试库")
    with redis.from_url(redis_url, socket_connect_timeout=3, socket_timeout=3) as client:
        if client.dbsize():
            raise SystemExit("测试 Redis 必须为空，不自动清库")
    _reset_tables(url)
    os.environ.update(DATABASE_URL=mysql, REDIS_URL=redis_url)
    return True


if sys.platform == "win32":
    import asyncio.windows_events

    class _PollingProactor(asyncio.windows_events.IocpProactor):
        def select(self, timeout=None):
            if timeout is None or timeout > 0.01:
                timeout = 0.01
            return super().select(timeout)

    class _NoPipeLoop(asyncio.ProactorEventLoop):
        def __init__(self, proactor=None):
            asyncio.base_events.BaseEventLoop.__init__(self)
            if proactor is None:
                proactor = _PollingProactor()
            self._proactor = proactor
            self._selector = proactor
            self._self_reading_future = None
            self._accept_futures = {}
            proactor.set_loop(self)
            self._ssock = None
            self._csock = None

        def _close_self_pipe(self):
            pass

        def _loop_self_reading(self, f=None):
            pass

    class _NoPipePolicy(asyncio.DefaultEventLoopPolicy):
        def new_event_loop(self):
            return _NoPipeLoop()


def install_loopback_fallback() -> bool:
    if sys.platform != "win32":
        return False
    try:
        a, b = socket.socketpair()
        a.close()
        b.close()
        return False
    except OSError:
        pass
    asyncio.set_event_loop_policy(_NoPipePolicy())
    return True
