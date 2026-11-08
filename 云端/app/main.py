import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import advice, device, events, group, iotda, report
from app.api.deps import ok
from app.cache import get_redis
from app.config import settings
from app.db import Base, engine
from app.schemas import Resp
from app.services.ingest import drain_event_queue

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    logger.info("数据库表已就绪（%s）", settings.database_url.split("://")[0])
    cache = get_redis()
    if not cache.available():
        logger.warning("Redis 不可用，服务以降级模式启动（缓存/去重/在线态为 no-op）")
    else:
        replayed = drain_event_queue()
        if replayed:
            logger.info("queue:events 启动重放 %d 条", replayed)
    yield
    cache.close()
    logger.info("服务已关闭")


app = FastAPI(
    title="挂脖终端颈椎负荷监测 · 云端服务",
    description="基于华为云 IoTDA + RDS + Redis 的颈椎负荷风险评估系统后端（API v1）。",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", summary="健康检查", response_model=Resp)
def health():
    return ok({"status": "up", "app": settings.app_name, "env": settings.env})


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"code": 1001, "msg": "参数校验失败，请检查请求参数", "data": None},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("未处理异常: %s", exc)
    return JSONResponse(
        status_code=500,
        content={"code": 5000, "msg": "服务器内部错误", "data": None},
    )


for module in (iotda, events, report, advice, device, group):
    app.include_router(module.router)