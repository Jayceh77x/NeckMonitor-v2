import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import advice, device, events, group, iotda, report, session_review
from app.api.deps import ok
from app.cache import get_redis
from app.config import settings
from app.db import Base, engine
from app.schemas import Resp
from app.services.ingest import replay_pending_events

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

IOTDA_PUSH_PATH = "/api/v1/iotda/push"


async def _queue_replay_loop() -> None:
    """运行期兜底重放：不只在启动时重放，DB/Redis 恢复后无需重启即可追回数据。"""
    while True:
        await asyncio.sleep(settings.queue_replay_interval_s)
        try:
            replayed = await asyncio.to_thread(replay_pending_events)
            if replayed:
                logger.info("兜底队列运行期重放 %d 条", replayed)
        except Exception:
            logger.exception("兜底队列运行期重放失败")


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    logger.info("数据库表已就绪（%s）", settings.database_url.split("://")[0])
    cache = get_redis()
    if not cache.available():
        logger.warning("Redis 不可用，服务以降级模式启动（缓存/去重/在线态为 no-op）")
    replayed = replay_pending_events()
    if replayed:
        logger.info("兜底队列启动重放 %d 条", replayed)
    replay_task = None
    if settings.queue_replay_interval_s > 0:
        replay_task = asyncio.create_task(_queue_replay_loop())
    yield
    if replay_task is not None:
        replay_task.cancel()
        try:
            await replay_task
        except asyncio.CancelledError:
            pass
    cache.close()
    logger.info("服务已关闭")


app = FastAPI(
    title="挂脖终端颈椎负荷监测 · 云端服务",
    description="基于华为云 IoTDA + RDS + Redis 的颈椎负荷风险评估系统后端（API v1）。",
    version="0.1.0",
    lifespan=lifespan,
)

_cors_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials="*" not in _cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", summary="健康检查", response_model=Resp)
def health():
    return ok({"status": "up", "app": settings.app_name, "env": settings.env})


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    if request.url.path == IOTDA_PUSH_PATH:
        return JSONResponse(status_code=200, content={"result_code": 0})
    return JSONResponse(
        status_code=422,
        content={"code": 1001, "msg": "参数校验失败，请检查请求参数", "data": None},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("未处理异常: %s", exc)
    if request.url.path == IOTDA_PUSH_PATH:
        return JSONResponse(status_code=200, content={"result_code": 0})
    return JSONResponse(
        status_code=500,
        content={"code": 5000, "msg": "服务器内部错误", "data": None},
    )


for module in (iotda, events, report, advice, device, group, session_review):
    app.include_router(module.router)
