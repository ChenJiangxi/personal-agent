"""用量：每人每天的模型调用次数和 token 数。

同一个人的对话和后台任务可能同时在跑，所以计数用数据库里的原子加法，
当天第一条记录用「冲突就跳过」的插入，避免两边同时插入时整轮对话报错。
"""

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import UsageDaily, User
from ..timeutil import now_local


def day_of(user: User) -> str:
    """用户时区的今天（条数和调用次数都按这个日期算）。"""
    return now_local(user.timezone).strftime("%Y-%m-%d")


_today = day_of


def _insert(s: AsyncSession):
    if s.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert


async def ensure_row(s: AsyncSession, user: User, day: str) -> None:
    """当天第一条记录：冲突就跳过，两边同时插入也不会报错。"""
    insert = _insert(s)
    await s.execute(
        insert(UsageDaily)
        .values(user_id=user.id, day=day, calls=0, prompt_tokens=0, completion_tokens=0, messages=0)
        .on_conflict_do_nothing(index_elements=["user_id", "day"])
    )


async def add(s: AsyncSession, user: User, calls: int = 1, usage: dict | None = None) -> None:
    day = _today(user)
    await ensure_row(s, user, day)
    usage = usage or {}
    await s.execute(
        update(UsageDaily)
        .where(UsageDaily.user_id == user.id, UsageDaily.day == day)
        .values(
            calls=UsageDaily.calls + calls,
            prompt_tokens=UsageDaily.prompt_tokens + int(usage.get("prompt_tokens") or 0),
            completion_tokens=UsageDaily.completion_tokens + int(usage.get("completion_tokens") or 0),
        )
    )


async def today(s: AsyncSession, user: User) -> dict:
    calls = await s.scalar(
        select(UsageDaily.calls).where(UsageDaily.user_id == user.id, UsageDaily.day == _today(user))
    )
    return {"calls": calls or 0, "limit": get_settings().user_daily_llm_calls}


async def over_limit(s: AsyncSession, user: User, factor: float = 1.0) -> bool:
    t = await today(s, user)
    return t["calls"] >= t["limit"] * factor
