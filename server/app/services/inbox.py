"""「你不在时」：主动消息发不出去时先存着，用户下次说话时由模型带一句。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import InboxItem, User
from ..timeutil import human_time, utcnow


async def put(s: AsyncSession, user: User, text: str) -> None:
    s.add(InboxItem(user_id=user.id, text=text[:1000]))
    await s.flush()


async def take(s: AsyncSession, user: User, limit: int = 5) -> str:
    """取出没送达的，标记为已送达，返回给提示用的文字；没有则空串。"""
    rows = (
        await s.execute(
            select(InboxItem).where(InboxItem.user_id == user.id, InboxItem.delivered_at.is_(None))
            .order_by(InboxItem.id).limit(limit)
        )
    ).scalars().all()
    now = utcnow()
    lines = []
    for it in rows:
        it.delivered_at = now
        lines.append(f"- （{human_time(it.created_at, user.timezone)}）{it.text}")
    await s.flush()
    return "\n".join(lines)


async def pending_count(s: AsyncSession, user: User) -> int:
    rows = (
        await s.execute(select(InboxItem.id).where(InboxItem.user_id == user.id, InboxItem.delivered_at.is_(None)))
    ).scalars().all()
    return len(rows)
