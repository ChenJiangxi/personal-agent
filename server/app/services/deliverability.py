"""每条提醒到点时能不能送到用户手上，设提醒时就告诉他，别等到点才悄悄没发出去。

微信只给两条路（见 reminders/delivery.py）：
- 服务号：用户上次在服务号发消息后 48 小时内，最多 5 条；
- 小程序订阅消息：用户每点一次「允许」攒一次，用一次少一次。

按下一次触发时间从早到晚排：落在服务号窗口里、窗口还有条数的算「服务号」；其余的依次用订阅额度，
用完了就是「可能收不到」。只看每条提醒的下一次；追问、提前叫的那一次不算（它们只在窗口里发）。
用户中途在服务号说了话，窗口会重新打开，这里算不到，所以只会偏保守。
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Reminder, User
from ..reminders.delivery import WINDOW, window_left
from . import users

PUSH_KINDS = ("notify", "agent", "followup", "habit")  # 到点要发消息的；盯着的事只在有变化时才发，不算


async def plan(s: AsyncSession, user: User) -> dict[int, str]:
    """reminder_id → "oa"（服务号送）/ "mp"（订阅消息送）/ "none"（可能收不到）。"""
    rows = (await s.execute(
        select(Reminder).where(Reminder.user_id == user.id, Reminder.status == "active",
                               Reminder.kind.in_(PUSH_KINDS), Reminder.next_fire_at.is_not(None))
        .order_by(Reminder.next_fire_at)
    )).scalars().all()
    oa_left = window_left(user)
    oa_until = user.oa_window_opened_at + WINDOW if oa_left > 0 else None
    budget = await users.credits(s, user.id) if user.mp_openid else 0
    out: dict[int, str] = {}
    for r in rows:
        if oa_until and r.next_fire_at <= oa_until and oa_left > 0:
            out[r.id] = "oa"
            oa_left -= 1
        elif budget > 0:
            out[r.id] = "mp"
            budget -= 1
        else:
            out[r.id] = "none"
    return out


async def annotate(s: AsyncSession, user: User, reminders: list[dict]) -> list[dict]:
    """给 reminder_out 出来的字典补上 delivery；不在计划里的（盯着的、已结束的）不加。"""
    if not reminders:
        return reminders
    p = await plan(s, user)
    for d in reminders:
        if isinstance(d, dict) and d.get("id") in p:
            d["delivery"] = p[d["id"]]
    return reminders
