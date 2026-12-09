import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text, update

from . import db, jobs, locks, startup
from .agent import llm, mcp_tools
from .api import router as api_router
from .api.calendar_feed import router as calendar_router
from .config import get_settings
from .models import ChatRequest, Task
from .reminders import holidays, worker
from .services import stickers
from .wechat import client as wechat_client
from .wechat.callback import router as oa_router
from .timeutil import utcnow
from .wechat.mp_push import router as mp_push_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx 在 INFO 级别会把完整网址写进日志，里面有 jscode2session 的 secret、access_token、地图 key
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    startup.run_checks(settings)
    db.init(settings.database_url)
    if settings.auto_create_tables:
        await db.create_all()
    await startup.check_schema(settings)
    # 进程重启后不能知道原工具是否已提交：标失败并等待用户核对，绝不自动重跑。
    async with db.session() as s:
        await s.execute(update(ChatRequest).where(ChatRequest.status == "running").values(
            status="failed", error="服务重启导致结果未知，请核对聊天记录后再决定是否重新发送"
        ))
        # 重启时还在跑的后台任务不会再有人接着跑：标失败，免得一直占着「同时最多 3 件」的名额
        await s.execute(update(Task).where(Task.status == "running").values(
            status="failed", progress="服务重启，这件事没办完，可以再交给我一次", finished_at=utcnow()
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


app = FastAPI(title="personal-agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(oa_router)
app.include_router(mp_push_router)
app.include_router(api_router)
app.include_router(calendar_router)
# 记事柴表情包：小程序直接按链接显示（域名要在 downloadFile 合法域名里）
app.mount("/static/stickers", StaticFiles(directory=stickers.DIR), name="stickers")
# 功能介绍页的六张图（不进小程序包，太大）
app.mount("/static/intro", StaticFiles(directory=stickers.DIR.parent / "intro"), name="intro")


@app.get("/livez")
async def livez():
    return {"ok": True}


@app.get("/healthz")
async def healthz():
    """数据库能写（只读、磁盘满都算不健康）、提醒引擎最近还在转。只给本机看（nginx 里限制了）。"""
    import time

    import os
    import shutil

    problems = []
    url = get_settings().database_url
    try:
        async with asyncio.timeout(3):
            async with db.session() as s:
                await s.execute(text("SELECT 1"))
                if not url.startswith("sqlite"):
                    # PostgreSQL：一条不命中任何行的 UPDATE，只读或权限不对时会报错；随后回滚
                    await s.execute(text("UPDATE users SET id = id WHERE id = -1"))
                    await s.rollback()
    except Exception as e:  # noqa: BLE001
        problems.append(f"database: {e.__class__.__name__}")
    if url.startswith("sqlite"):
        # SQLite 写探测要拿写锁，别的事务在写时会白等：改成看文件能不能写、磁盘还剩多少
        path = url.split("///", 1)[-1]
        folder = os.path.dirname(os.path.abspath(path)) or "."
        if not os.access(path, os.W_OK) or not os.access(folder, os.W_OK):
            problems.append("database: not writable")
        elif shutil.disk_usage(folder).free < 200 * 1024 * 1024:
            problems.append("disk: less than 200MB free")
    stale = time.time() - worker.last_tick_at
    if stale > max(180, get_settings().worker_interval_sec * 6):
        problems.append(f"reminder worker idle {int(stale)}s")
    if problems:
        return JSONResponse({"ok": False, "problems": problems}, status_code=503)
    return {"ok": True}
