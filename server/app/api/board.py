from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..agent import tools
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
    from ..services import usage
    from ..services.tasks import task_out

    props = (
        await s.execute(
            select(Proposal).where(Proposal.user_id == user.id, Proposal.status == "pending").order_by(Proposal.id.desc())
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
        "upcoming": [reminder_out(r) for r in active if r.kind != "watch"],
        "recent": [occurrence_out(o, r, tz) for o, r in recent],
        "goals": await goals_svc.board(s, user),
        "todo": await records_svc.todo_day(s, user),
        "todo_week": await records_svc.week_counts(s, user),
        "usage": await usage.today(s, user),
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


@router.delete("/reminders/{reminder_id}")
async def cancel_reminder(
    reminder_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    r = await s.get(Reminder, reminder_id)
    if r is None or r.user_id != user.id:
        raise HTTPException(404, "找不到这个提醒")
    r.status = "cancelled"
    r.next_fire_at = None
    await s.commit()
    return {"ok": True}
