"""它了解的你（画像 + 记忆条目）、订阅额度、后台任务、约定、技能。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Memory, StandingIntent, Task, User
from ..services import intents, memory, skills, users
from ..services.tasks import task_out
from ..timeutil import iso_local
from .deps import current_user, get_session

router = APIRouter()


def _profile_out(p, tz: str) -> dict:
    return {"directives": p.directives or "", "core": p.core or "", "updated_at": iso_local(p.updated_at, tz)}


@router.get("/memories")
async def list_memories(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    p = await memory.get_profile(s, user)
    rows = (
        await s.execute(
            select(Memory).where(Memory.user_id == user.id, Memory.status == "active").order_by(Memory.observed_at.desc())
        )
    ).scalars().all()
    await s.commit()
    return {"profile": _profile_out(p, user.timezone), "items": [memory.memory_out(m, user.timezone) for m in rows]}


class ProfileIn(BaseModel):
    directives: str | None = Field(default=None, max_length=1500)
    core: str | None = Field(default=None, max_length=2000)


@router.patch("/memories/profile")
async def patch_profile(body: ProfileIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    p = None
    for section in ("directives", "core"):
        text = getattr(body, section)
        if text is not None:
            try:
                p = await memory.update_profile(s, user, section, full_text=text, reason="user")
            except memory.CapExceeded as e:
                raise HTTPException(400, str(e)) from None
    p = p or await memory.get_profile(s, user)
    await s.commit()
    return {"profile": _profile_out(p, user.timezone)}


@router.delete("/memories/{memory_id}")
async def delete_memory(memory_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    m = await s.get(Memory, memory_id)
    if m is None or m.user_id != user.id:
        raise HTTPException(404, "找不到这条记忆")
    await s.delete(m)
    await s.commit()
    return {"ok": True}


class SubscriptionIn(BaseModel):
    template_id: str
    accepted: bool


@router.post("/subscriptions")
async def report_subscription(
    body: SubscriptionIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    """前端 wx.requestSubscribeMessage 返回 accept 时上报：额度 +1。"""
    if body.template_id != get_settings().mp_reminder_template_id:
        raise HTTPException(400, "未知的模板")
    row = await users.credit_row(s, user.id, body.template_id)
    if body.accepted:
        row.credits += 1
    await s.commit()
    return {"credits": row.credits}


@router.get("/tasks")
async def list_tasks(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    rows = (
        await s.execute(select(Task).where(Task.user_id == user.id).order_by(Task.id.desc()).limit(20))
    ).scalars().all()
    return {"items": [task_out(t, user.timezone) for t in rows]}


@router.get("/tasks/{task_id}")
async def get_task(task_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    t = await s.get(Task, task_id)
    if t is None or t.user_id != user.id:
        raise HTTPException(404, "找不到这个任务")
    return task_out(t, user.timezone, full=True)


@router.delete("/tasks/{task_id}")
async def cancel_task(task_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    t = await s.get(Task, task_id)
    if t is None or t.user_id != user.id:
        raise HTTPException(404, "找不到这个任务")
    if t.status in ("queued", "running"):
        from ..timeutil import utcnow

        t.status, t.progress, t.finished_at = "cancelled", "已取消", utcnow()
    await s.commit()
    return {"ok": True}


@router.get("/intents")
async def list_intents(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    rows = (
        await s.execute(
            select(StandingIntent).where(StandingIntent.user_id == user.id, StandingIntent.state == "armed")
            .order_by(StandingIntent.id.desc())
        )
    ).scalars().all()
    return {"items": [intents.intent_out(i, user.timezone) for i in rows]}


@router.delete("/intents/{intent_id}")
async def cancel_intent(intent_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    i = await s.get(StandingIntent, intent_id)
    if i is None or i.user_id != user.id:
        raise HTTPException(404, "找不到这个约定")
    i.state = "cancelled"
    await s.commit()
    return {"ok": True}


@router.get("/skills")
async def list_skills(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return {"items": await skills.catalog(s, user)}
