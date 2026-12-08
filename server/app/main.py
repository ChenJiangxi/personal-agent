import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text, update

from . import db, jobs, locks
from .agent import llm, mcp_tools
from .api import router as api_router
from .api.calendar_feed import router as calendar_router
from .config import get_settings
from .models import ChatRequest
from .reminders import holidays, worker
from .wechat import client as wechat_client
from .wechat.callback import router as oa_router
from .wechat.mp_push import router as mp_push_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    db.init(settings.database_url)
    if settings.auto_create_tables:
        await db.create_all()
    # 进程重启后不能知道原工具是否已提交：标失败并等待用户核对，绝不自动重跑。
    async with db.session() as s:
        await s.execute(update(ChatRequest).where(ChatRequest.status == "running").values(
            status="failed", error="服务重启导致结果未知，请核对聊天记录后再决定是否重新发送"
        ))
        await s.commit()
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
app.include_router(mp_push_router)
app.include_router(api_router)
app.include_router(calendar_router)


@app.get("/livez")
async def livez():
    return {"ok": True}


@app.get("/healthz")
async def healthz():
    try:
        async with asyncio.timeout(3):
            async with db.session() as s:
                await s.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": False}, status_code=503)
    return {"ok": True}
