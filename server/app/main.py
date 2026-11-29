import asyncio
import logging
from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import db, jobs, locks
from .agent import llm, mcp_tools
from .api import router as api_router
from .api.calendar_feed import router as calendar_router
from .config import get_settings
from .reminders import holidays, worker
from .wechat import client as wechat_client
from .wechat.callback import router as oa_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    db.init(settings.database_url)
    if settings.auto_create_tables:
        await db.create_all()
    holidays.load()
    try:
        await mcp_tools.refresh(force=True)
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).exception("MCP 工具列表拉取失败，先不用外部服务")
    stop = asyncio.Event()
    worker_task = asyncio.create_task(worker.run(stop), name="reminder-worker")
    jobs_task = asyncio.create_task(jobs.run(stop), name="background-jobs")
    try:
        yield
    finally:
        stop.set()
        await worker_task
        await jobs_task
        await locks.drain()
        from . import tracing

        await tracing.drain()
        await llm.close()
        await wechat_client.close()
        await db.dispose()


app = FastAPI(title="personal-agent", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(oa_router)
app.include_router(api_router)
app.include_router(calendar_router)
# 小程序大数字用的字体（wx.loadFontFace 的备用地址），见 docs/licenses/Nunito-OFL.txt
app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")


@app.get("/healthz")
async def healthz():
    return {"ok": True}
