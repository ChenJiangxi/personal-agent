"""全链路记录：一次完整的运行（一轮对话、一个后台任务、一次自动化、一份早报……）里调了几次模型、
哪家模型服务、多少 token、每个工具多久、哪一步出的错，都记下来。

用法：在入口处 `async with tracing.trace("chat", user.id, 标题):`；里面的模型调用（agent/llm.py）和
工具调用（agent/tools.py）会自动记到当前这次运行上。嵌套时沿用外层那次。

写库放在后台任务里做、用单独的会话：不阻塞主流程，也不会在主会话还占着 SQLite 写锁时互相等。
保留 14 天（jobs.prune 删）。看记录用 scripts/traces.py。
"""

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime

from .timeutil import utcnow

log = logging.getLogger(__name__)

MAX_SPANS = 200


@dataclass
class Run:
    id: str
    user_id: int | None
    kind: str
    title: str
    started_at: datetime
    t0: float
    spans: list[dict] = field(default_factory=list)
    llm_calls: int = 0
    tool_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0  # 输入里命中服务商缓存的部分（便宜约 50 倍）
    fallback_used: bool = False
    status: str = "ok"
    error: str = ""


_cur: ContextVar[Run | None] = ContextVar("trace_run", default=None)
_pending: set[asyncio.Task] = set()


def current() -> Run | None:
    return _cur.get()


@asynccontextmanager
async def trace(kind: str, user_id: int | None, title: str = ""):
    outer = _cur.get()
    if outer is not None:
        yield outer
        return
    run = Run(id=uuid.uuid4().hex, user_id=user_id, kind=kind[:16], title=(title or "")[:120],
              started_at=utcnow(), t0=time.monotonic())
    token = _cur.set(run)
    try:
        yield run
    except BaseException as e:
        run.status = "error"
        run.error = f"{e.__class__.__name__}: {str(e)[:250]}"
        raise
    finally:
        _cur.reset(token)
        ms = int((time.monotonic() - run.t0) * 1000)
        if run.llm_calls or run.tool_calls or run.status == "error":
            log.info("运行 %s %s 用户 %s：%s，%s ms，模型 %s 次（%s→%s token，输入命中缓存 %s%%）%s，工具 %s 次",
                     run.id[:8], run.kind, run.user_id, run.status, ms, run.llm_calls, run.tokens_in, run.tokens_out,
                     round(run.tokens_cached * 100 / run.tokens_in) if run.tokens_in else 0,
                     "，用了备用模型" if run.fallback_used else "", run.tool_calls)
            task = asyncio.create_task(_save(run, ms))
            _pending.add(task)
            task.add_done_callback(_pending.discard)


def _offset(run: Run) -> int:
    return int((time.monotonic() - run.t0) * 1000)


def add_llm(model: str, provider: str, ok: bool, ms: int, tokens_in: int = 0, tokens_out: int = 0,
            detail: str = "", tokens_cached: int = 0) -> None:
    run = _cur.get()
    if run is None:
        return
    run.llm_calls += 1
    run.tokens_in += tokens_in
    run.tokens_out += tokens_out
    run.tokens_cached += tokens_cached
    if provider == "fallback":
        run.fallback_used = True
    if len(run.spans) < MAX_SPANS:
        run.spans.append({"kind": "llm", "name": model[:80], "provider": provider, "ok": ok, "ms": ms,
                          "tokens_in": tokens_in, "tokens_out": tokens_out, "detail": detail[:300],
                          "offset_ms": max(0, _offset(run) - ms)})


def add_tool(name: str, ok: bool, ms: int, detail: str = "") -> None:
    run = _cur.get()
    if run is None:
        return
    run.tool_calls += 1
    if len(run.spans) < MAX_SPANS:
        run.spans.append({"kind": "tool", "name": name[:80], "provider": "", "ok": ok, "ms": ms, "tokens_in": 0,
                          "tokens_out": 0, "detail": detail[:300], "offset_ms": max(0, _offset(run) - ms)})


async def _save(run: Run, ms: int) -> None:
    from . import db
    from .models import Trace, TraceSpan

    try:
        async with db.session() as s:
            s.add(Trace(id=run.id, user_id=run.user_id, kind=run.kind, title=run.title, status=run.status,
                        error=run.error[:300], started_at=run.started_at, ms=ms, llm_calls=run.llm_calls,
                        tool_calls=run.tool_calls, tokens_in=run.tokens_in, tokens_out=run.tokens_out, tokens_cached=run.tokens_cached,
                        fallback_used=run.fallback_used))
            await s.flush()
            for sp in run.spans:
                s.add(TraceSpan(trace_id=run.id, **sp))
            await s.commit()
    except Exception:  # noqa: BLE001  记录失败不影响任何功能
        log.warning("运行记录 %s 没写进去", run.id[:8], exc_info=True)


async def drain() -> None:
    """服务关闭前等还没写完的记录。"""
    if _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)
