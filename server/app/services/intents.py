"""事件约定：每轮在代码里做关键词匹配（不花模型），命中的写进提示。"""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import StandingIntent, User
from ..timeutil import iso_local, utcnow


def intent_out(i: StandingIntent, tz: str) -> dict:
    return {
        "id": i.id, "triggers": i.triggers or [], "note": i.note, "fires": i.fires, "max_fires": i.max_fires,
        "state": i.state, "expires_at": iso_local(i.expires_at, tz),
    }


async def create(s: AsyncSession, user: User, triggers: list[str], note: str, days: int = 90) -> StandingIntent:
    trig = [t.strip() for t in triggers or [] if t and t.strip()][:6]
    if not trig or not (note or "").strip():
        raise ValueError("要有触发词和要提醒的内容")
    i = StandingIntent(user_id=user.id, triggers=trig, note=note.strip()[:300],
                       expires_at=utcnow() + timedelta(days=max(1, min(365, days))))
    s.add(i)
    await s.flush()
    return i


async def match(s: AsyncSession, user: User, text: str) -> list[StandingIntent]:
    """命中的约定记一次触发；过期的、触发满的顺手关掉。"""
    if not text:
        return []
    now = utcnow()
    rows = (
        await s.execute(select(StandingIntent).where(StandingIntent.user_id == user.id, StandingIntent.state == "armed"))
    ).scalars().all()
    low = text.lower()
    hits = []
    for i in rows:
        if i.expires_at < now:
            i.state = "expired"
            continue
        if i.last_fired_at and now - i.last_fired_at < timedelta(hours=i.cooldown_hours):
            continue
        if any(t.lower() in low for t in i.triggers or []):
            i.fires += 1
            i.last_fired_at = now
            if i.fires >= i.max_fires:
                i.state = "done"
            hits.append(i)
    await s.flush()
    return hits
