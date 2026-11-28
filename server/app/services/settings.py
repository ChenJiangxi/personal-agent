"""用户设置里需要额外动作的几项：城市（查坐标）、每周预览（建或停一个系统提醒）。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..agent import info
from ..models import Reminder, User
from ..reminders.schedule import next_fire
from ..timeutil import utcnow

WEEKLY_KEY = "weekly_preview"
WEEKLY_RULE = {"freq": "weekly", "time": "20:00", "weekdays": [7], "day": None}
WEEKLY_PROMPT = (
    "给用户发下周预览：按天列出下周已经设好的提醒和要跟进的事；"
    "如果知道用户所在城市，查一下未来几天天气，有雨或降温就提一句；"
    "最后一句提醒用户还有什么要我记的直接说。控制在 200 字以内。"
)


async def set_city(user: User, city: str) -> None:
    city = city.strip()[:32]
    if not city:
        raise ValueError("城市不能为空")
    try:
        geo = await info.geocode(city)
    except Exception:  # noqa: BLE001
        geo = None
    user.city = city
    user.lat, user.lon = (geo["lat"], geo["lon"]) if geo else (None, None)


async def set_weekly_preview(s: AsyncSession, user: User, on: bool) -> None:
    user.weekly_preview = on
    existing = (
        await s.execute(
            select(Reminder).where(
                Reminder.user_id == user.id, Reminder.system_key == WEEKLY_KEY, Reminder.status == "active"
            )
        )
    ).scalars().all()
    if on and not existing:
        s.add(
            Reminder(
                user_id=user.id, title="下周预览", kind="agent", prompt=WEEKLY_PROMPT, repeat=dict(WEEKLY_RULE),
                timezone=user.timezone, next_fire_at=next_fire(WEEKLY_RULE, user.timezone, utcnow()),
                require_confirm=False, system_key=WEEKLY_KEY,
            )
        )
    if not on:
        for r in existing:
            r.status, r.next_fire_at = "cancelled", None
    await s.flush()
