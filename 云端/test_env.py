"""测试环境兼容层。

install_loopback_fallback：CodeArts 沙箱禁止 loopback 时，asyncio 自管道无法建立。
仅在 socketpair 不可用时启用：改用无自管道 + 10ms 轮询的 Proactor 事件循环，
让 TestClient 仍能在无网络沙箱内驱动 ASGI 应用。正常机器不改变默认行为。

setup_real_stack：smoke_test / contract_test 的 --real 档共用。
用 .env 的真实 MySQL/Redis，但 MySQL 换 *_test 库、Redis 换 db 1 并清空，
不污染 neck_monitor 正式库（sim-001 演示数据在里面）。
"""
import asyncio
import os
import socket
import sys
from pathlib import Path


def _read_env_file(path: Path) -> dict:
    env = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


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


def setup_real_stack() -> bool:
    if "--real" not in sys.argv:
        return False
    from sqlalchemy.engine import make_url

    env = _read_env_file(Path(__file__).resolve().parent / ".env")
    db_url = env.get("DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not db_url:
        raise SystemExit("--real 档需要在 云端/.env 配置 DATABASE_URL（含账号密码），仓库不保存任何默认密码")
    url = make_url(db_url)
    if url.drivername.startswith("mysql"):
        url = url.set(database=f"{url.database}_test")
        _reset_tables(url)
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    redis_url = env.get("REDIS_URL") or "redis://127.0.0.1:6379/0"
    if redis_url.count("/") >= 3:
        redis_url = redis_url.rsplit("/", 1)[0] + "/1"
    os.environ["REDIS_URL"] = redis_url
    try:
        import redis

        client = redis.from_url(redis_url, socket_connect_timeout=3, socket_timeout=3)
        client.flushdb()
        client.close()
    except Exception as exc:
        raise SystemExit(f"--real 档要求 Redis db1 可用且可清空，否则去重/队列用例会假绿：{exc}")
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