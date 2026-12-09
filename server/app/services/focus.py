"""专注：从一件待办开始，定好分钟数；结束时问做完没有，做完就把那件勾掉。

计时在小程序里走（存的是结束时刻，离开页面再回来也接得上）；服务端另设一条到点提醒，
用户切走了也能收到「专注结束」。提前结束或放弃时，把那条提醒取消。
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import FocusSession, ListItem, Reminder, User
from ..timeutil import iso_local, utcnow
from . import records

MIN_MIN, MAX_MIN = 5, 120


def _ms(dt: datetime) -> int:
    """库里存的是不带时区的 UTC 时间。"""
    return int((dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() * 1000)


def session_out(f: FocusSession, tz: str) -> dict:
    return {
        "id": f.id,
        "item_id": f.item_id,
        "title": f.title,
        "minutes": f.planned_min,
        "started_at": iso_local(f.started_at, tz),
        "ends_at": iso_local(f.ends_at, tz),
        "ends_at_ms": _ms(f.ends_at),
        "now_ms": _ms(utcnow()),  # 小程序用两者之差倒计时，手机时钟不准也不影响
        "status": f.status,
        "actual_min": f.actual_min,
    }


async def sweep(s: AsyncSession, user: User) -> None:
    """到点 30 分钟后还没收尾的（用户让它自己走完、没回来点），按计划的分钟数记成做完，回顾和热力图才算得上。"""
    await s.execute(
        update(FocusSession)
        .where(FocusSession.user_id == user.id, FocusSession.status == "running",
               FocusSession.ends_at <= utcnow() - timedelta(minutes=30))
        .values(status="done", ended_at=FocusSession.ends_at, actual_min=FocusSession.planned_min)
    )
    await s.flush()


async def current(s: AsyncSession, user: User) -> FocusSession | None:
    """进行中的那一次（到点后 30 分钟内还算，等用户回来回答做完没有）。"""
    await sweep(s, user)
    return (await s.execute(
        select(FocusSession).where(FocusSession.user_id == user.id, FocusSession.status == "running",
                                   FocusSession.ends_at > utcnow() - timedelta(minutes=30))
        .order_by(FocusSession.id.desc()).limit(1)
    )).scalar_one_or_none()


async def start(s: AsyncSession, user: User, *, minutes: int, item_id: int | None = None, title: str = "") -> FocusSession:
    minutes = max(MIN_MIN, min(MAX_MIN, int(minutes)))
    item = None
    if item_id:
        item = await s.get(ListItem, item_id)
        if item is None or not await records.can_edit(s, user, item):
            raise ValueError("找不到这件待办")
        title = item.content
    title = (title or "").strip()[:200] or "专注一会儿"
    # 之前没结束的，按放弃处理，同一时间只有一次专注
    old = await current(s, user)
    if old is not None:
        await _close(s, old, "cancelled")
    now = utcnow()
    f = FocusSession(user_id=user.id, item_id=item.id if item else None, title=title, planned_min=minutes,
                     started_at=now, ends_at=now + timedelta(minutes=minutes))
    r = Reminder(user_id=user.id, title=f"专注结束：{title}"[:100], note="做完了吗？回我一句，或者在小程序里勾掉。",
                 kind="notify", timezone=user.timezone, at=f.ends_at, next_fire_at=f.ends_at,
                 require_confirm=False, system_key="focus")
    s.add_all([f, r])
    await s.flush()
    f.reminder_id = r.id
    await s.flush()
    return f


async def _close(s: AsyncSession, f: FocusSession, status: str) -> None:
    now = utcnow()
    if status == "cancelled" and now >= f.ends_at:
        status = "done"  # 已经到点了：时间是实打实专注过的，不算放弃
    f.status = status
    f.ended_at = now
    f.actual_min = max(0, round((min(now, f.ends_at) - f.started_at).total_seconds() / 60))
    if f.reminder_id:
        r = await s.get(Reminder, f.reminder_id)
        if r is not None and r.status == "active":  # 还没到点：到点那条不用发了
            r.status, r.next_fire_at = "cancelled", None
    await s.flush()


async def finish(s: AsyncSession, user: User, f: FocusSession, *, cancelled: bool = False,
                 done_item: bool = False) -> ListItem | None:
    """结束一次专注。done_item：那件待办也做完了，顺手勾掉。返回勾掉的那件。"""
    if f.status == "running":
        await _close(s, f, "cancelled" if cancelled else "done")
    item = None
    if done_item and f.item_id:
        item = await s.get(ListItem, f.item_id)
        if item is not None and await records.can_edit(s, user, item) and not item.done:
            item.done, item.done_at = True, utcnow()
            await s.flush()
    return item


async def minutes_between(s: AsyncSession, user: User, a, b) -> tuple[int, int]:
    """[a, b) 之间专注了几分钟、几次（只算没放弃的）。"""
    await sweep(s, user)
    row = (await s.execute(
        select(func.coalesce(func.sum(FocusSession.actual_min), 0), func.count())
        .where(FocusSession.user_id == user.id, FocusSession.status == "done",
               FocusSession.started_at >= a, FocusSession.started_at < b)
    )).one()
    return int(row[0] or 0), int(row[1] or 0)
