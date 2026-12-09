"""进程内的小工具：每个用户一把锁（同一个人的消息按顺序处理），以及后台任务的引用集合。

只适用于单实例部署；多实例时要换成数据库行锁或 Redis 锁。
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Coroutine

log = logging.getLogger(__name__)

_user_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
_tasks: set[asyncio.Task] = set()


def user_lock(user_id: int) -> asyncio.Lock:
    return _user_locks[user_id]


def spawn(coro: Coroutine, name: str = "") -> asyncio.Task:
    task = asyncio.create_task(coro, name=name or None)
    _tasks.add(task)

    def _done(t: asyncio.Task):
        _tasks.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.error("后台任务出错 %s", name, exc_info=t.exception())

    task.add_done_callback(_done)
    return task


async def drain(timeout: float = 10.0) -> None:
    """停机时等后台协程收尾；到点还没完的取消掉，免得停机卡住、被 systemd 强杀。"""
    if _tasks:
        _done, pending = await asyncio.wait(list(_tasks), timeout=timeout)
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.wait(pending, timeout=3)
