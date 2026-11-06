"""测试环境兼容层：CodeArts 沙箱禁止 loopback 时，asyncio 自管道无法建立。

仅在 socketpair 不可用时启用：改用无自管道 + 10ms 轮询的 Proactor 事件循环，
让 TestClient 仍能在无网络沙箱内驱动 ASGI 应用。正常机器不改变默认行为。
"""
import asyncio
import socket
import sys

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