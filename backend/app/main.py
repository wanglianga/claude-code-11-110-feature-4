"""FastAPI 入口：建表、模拟时钟初始化、后台结算扫描与异常统一处理。"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from . import clock as clock_svc
from . import services
from .config import get_settings
from .db import SessionLocal, engine
from .errors import DomainError
from .models import Base
from .routers import auth, bids, clock, debug, items, packing, wallet
from .seed import seed_all

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("auction")

settings = get_settings()


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    # 接受序号全局序列
    with engine.begin() as conn:
        conn.execute(text("CREATE SEQUENCE IF NOT EXISTS accept_seq_seq START 1"))
    db = SessionLocal()
    try:
        clock_svc.init_clock(db)
        db.commit()
        seed_all(db)
    finally:
        db.close()


_stop_sweep = threading.Event()


def _sweep_loop() -> None:
    """后台结算器：虚拟时钟到截止先结算，之后委托接口自然拒绝新报。"""
    while not _stop_sweep.wait(settings.sweep_interval_ms / 1000):
        db = SessionLocal()
        try:
            services.settle_due_items(db)
        except Exception:  # noqa: BLE001 — 扫描线程不能因单次异常退出
            db.rollback()
            logger.exception("结算扫描异常，将在下轮重试")
        finally:
            db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    thread = threading.Thread(target=_sweep_loop, name="settle-sweep", daemon=True)
    thread.start()
    yield
    _stop_sweep.set()


app = FastAPI(
    title="社团积分模拟竞拍平台",
    description="本地虚构资料、积分无现金价值；限价仅委托人本人可见，主持人不可偷看。",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(DomainError)
async def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "auction-sim"}


app.include_router(auth.router)
app.include_router(clock.router)
app.include_router(items.router)
app.include_router(bids.router)
app.include_router(wallet.router)
app.include_router(packing.router)
if settings.debug:
    app.include_router(debug.router)
