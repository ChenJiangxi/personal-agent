from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..agent import tools
from ..services import deliverability
from ..models import Occurrence, Reminder, User
from ..schemas import occurrence_out, reminder_out
from ..timeutil import utcnow
from .deps import current_user, get_session

router = APIRouter()


@router.get("/board")
async def board(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    tz = user.timezone
    base = (
        select(Occurrence, Reminder)
        .join(Reminder, Reminder.id == Occurrence.reminder_id)
        .where(Occurrence.user_id == user.id)
    )
    pending = (
        await s.execute(base.where(Occurrence.status.in_(("sent", "pending"))).order_by(Occurrence.scheduled_at))
    ).all()
    recent = (
        await s.execute(
            base.where(
                Occurrence.status.in_(("confirmed", "missed", "undelivered", "done")),
                Occurrence.scheduled_at >= utcnow() - timedelta(days=7),
                Reminder.kind != "watch",
            )
            .order_by(Occurrence.scheduled_at.desc())
            .limit(30)
        )
    ).all()
    active = (
        await s.execute(
            select(Reminder)
            .where(Reminder.user_id == user.id, Reminder.status == "active")
            .order_by(Reminder.next_fire_at)
        )
    ).scalars().all()
    from ..models import Proposal, Task
    from ..services import proposals as proposal_svc
    from ..services import goals as goals_svc
    from ..services import records as records_svc
    from ..services import usage, users
    from ..services.tasks import task_out

    props = (
        await s.execute(
            select(Proposal).where(
                Proposal.user_id == user.id,
                Proposal.status == "pending",
                Proposal.created_at >= utcnow() - proposal_svc.EXPIRE_AFTER,
            ).order_by(Proposal.id.desc())
        )
    ).scalars().all()
    props = [proposal_svc.proposal_out(p, tz) for p in props]
    tasks = (
        await s.execute(
            select(Task).where(
                Task.user_id == user.id,
                (Task.status.in_(("queued", "running"))) | (Task.finished_at >= utcnow() - timedelta(hours=24)),
            ).order_by(Task.id.desc()).limit(10)
        )
    ).scalars().all()
    return {
        "proposals": [p for p in props if p["status"] == "pending"],
        "pending": [occurrence_out(o, r, tz) for o, r in pending],
        "tasks": [task_out(t, tz) for t in tasks if t.status != "cancelled"],
        "watches": [reminder_out(r) for r in active if r.kind == "watch"],
        # 每条带 delivery：oa / mp / none（到点可能收不到，页面上标出来让用户补上通知）
        "upcoming": await deliverability.annotate(s, user, [reminder_out(r) for r in active if r.kind != "watch"]),
        "recent": [occurrence_out(o, r, tz) for o, r in recent],
        "goals": await goals_svc.board(s, user),
        "todo": await records_svc.todo_day(s, user),
        "todo_week": await records_svc.week_counts(s, user),
        "usage": await usage.today(s, user),
        "credits": await users.credits(s, user.id),
        "weather": await _weather(user),
    }


_WEATHER_CACHE: dict[tuple, tuple[float, dict]] = {}


async def _weather(user: User) -> dict | None:
    """「今天」页顶部的天气：有城市坐标才查；同一地点 30 分钟内用缓存；查不到就不显示，不拖慢页面。"""
    import asyncio
    import time

    from ..agent import info

    if user.lat is None or user.lon is None:
        return None
    key = (round(user.lat, 2), round(user.lon, 2))
    hit = _WEATHER_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < 1800:
        return hit[1]
    try:
        w = await asyncio.wait_for(info.weather(user.lat, user.lon, days=1), 3)
    except Exception:  # noqa: BLE001
        return hit[1] if hit else None
    today = (w.get("days") or [{}])[0]
    out = {"city": user.city or "", "temp": w["now"].get("temp"), "text": w["now"].get("weather") or "",
           "icon": w["now"].get("icon") or "cloud",
           "high": today.get("high"), "low": today.get("low"), "rain_chance": today.get("rain_chance")}
    if len(_WEATHER_CACHE) > 2000:
        _WEATHER_CACHE.clear()
    _WEATHER_CACHE[key] = (time.monotonic(), out)
    return out


async def _occ(s: AsyncSession, user: User, occ_id: int) -> tuple[Occurrence, Reminder]:
    occ = await s.get(Occurrence, occ_id)
    if occ is None or occ.user_id != user.id:
        raise HTTPException(404, "找不到这条提醒")
    return occ, await s.get(Reminder, occ.reminder_id)


@router.get("/occurrences/{occ_id}")
async def get_occurrence(occ_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    occ, r = await _occ(s, user, occ_id)
    return occurrence_out(occ, r, user.timezone)


@router.post("/occurrences/{occ_id}/confirm")
async def confirm_occurrence(
    occ_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    occ, r = await _occ(s, user, occ_id)
    await tools.confirm(s, user, occ)
    await s.commit()
    return occurrence_out(occ, r, user.timezone)


class SnoozeIn(BaseModel):
    minutes: int = Field(default=10, ge=1, le=1440)


@router.post("/occurrences/{occ_id}/snooze")
async def snooze_occurrence(
    occ_id: int, body: SnoozeIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    occ, r = await _occ(s, user, occ_id)
    if occ.status == "confirmed":
        raise HTTPException(400, "已经确认过了")
    await tools.snooze(s, user, occ, body.minutes)
    await s.commit()
    return occurrence_out(occ, r, user.timezone)


class ReminderTime(BaseModel):
    at: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")  # 一次性的：改到哪天几点
    time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")  # 重复的：改成每次几点


@router.patch("/reminders/{reminder_id}")
async def change_reminder_time(
    reminder_id: int, body: ReminderTime, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    """卡片和「今天」页上直接改时间，不用打字。走和模型同一个 update_reminder，记进「做过的事」。"""
    import json

    r = await s.get(Reminder, reminder_id)
    if r is None or r.user_id != user.id or r.status != "active":
        raise HTTPException(404, "找不到这个提醒")
    if r.repeat:
        if not body.time:
            raise HTTPException(400, "重复的提醒只能改每次几点")
        args = {"reminder_id": r.id, "repeat": {**r.repeat, "time": body.time}}
    else:
        if not body.at:
            raise HTTPException(400, "要给新的日期和时间")
        args = {"reminder_id": r.id, "at": body.at}
    result, action = await tools.execute(s, user, "update_reminder", json.dumps(args, ensure_ascii=False), confirmed=True)
    if not result.get("ok"):
        raise HTTPException(400, result.get("error") or "没改成")
    return {"reminder": (action or {}).get("reminder"), "next": result.get("next")}


@router.delete("/reminders/{reminder_id}")
async def cancel_reminder(
    reminder_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    r = await s.get(Reminder, reminder_id)
    if r is None or r.user_id != user.id:
        raise HTTPException(404, "找不到这个提醒")
    r.status = "cancelled"
    r.next_fire_at = None
    await s.execute(
        update(Occurrence)
        .where(Occurrence.reminder_id == r.id, Occurrence.status.in_(("pending", "sent")))
        .values(status="cancelled", next_nag_at=None)
    )
    await s.commit()
    return {"ok": True}
