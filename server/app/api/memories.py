"""它了解的你（画像 + 记忆条目）、订阅额度、后台任务、约定、技能。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Memory, StandingIntent, Task, User
from ..services import intents, memory, safety, skills, users
from ..services.tasks import task_out
from ..timeutil import iso_local, utcnow
from .deps import current_user, get_session

router = APIRouter()


def _profile_out(p, tz: str) -> dict:
    return {"directives": p.directives or "", "core": p.core or "", "updated_at": iso_local(p.updated_at, tz)}


@router.get("/memories")
async def list_memories(archived: int = 0, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from sqlalchemy import func

    p = await memory.get_profile(s, user)
    status = "archived" if archived else "active"
    rows = (
        await s.execute(
            select(Memory).where(Memory.user_id == user.id, Memory.status == status).order_by(Memory.observed_at.desc())
        )
    ).scalars().all()
    archived_count = (await s.execute(select(func.count()).select_from(Memory).where(
        Memory.user_id == user.id, Memory.status == "archived"))).scalar_one()
    titles = await memory.scope_titles(s, user, list(rows))
    await s.commit()
    # 分组顺序：先「关于你」（没有范围的），再按各个专属页面、目标、人
    groups = [{"key": "general", "title": "关于你"}]
    seen = set()
    for m in rows:
        key = f"{m.scope_type}:{m.scope_id}" if m.scope_type and m.scope_id else ""
        if key and key not in seen and titles.get((m.scope_type, m.scope_id)):
            seen.add(key)
            groups.append({"key": key, "title": titles[(m.scope_type, m.scope_id)]})
    return {"profile": _profile_out(p, user.timezone), "items": [memory.memory_out(m, user.timezone, titles) for m in rows],
            "groups": groups, "archived_count": archived_count}


@router.post("/memories/{memory_id}/restore")
async def restore_memory(memory_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    m = await s.get(Memory, memory_id)
    if m is None or m.user_id != user.id:
        raise HTTPException(404, "找不到这条记忆")
    if m.status != "archived":
        raise HTTPException(400, "这条记忆没有被收起来")
    dup = (await s.execute(select(Memory).where(Memory.user_id == user.id, Memory.status == "active",
                                                Memory.content == m.content).limit(1))).scalars().first()
    if dup is not None:
        await s.delete(m)  # 已经又记了一条一样的：留新的，旧的不再放回来
        await s.commit()
        return memory.memory_out(dup, user.timezone, await memory.scope_titles(s, user, [dup]))
    m.status, m.archived_reason = "active", ""
    if m.valid_until and m.valid_until < utcnow():
        m.valid_until = None  # 用户主动放回来的过期计划：不再按过期处理
    await s.commit()
    return memory.memory_out(m, user.timezone, await memory.scope_titles(s, user, [m]))


class ProfileIn(BaseModel):
    directives: str | None = Field(default=None, max_length=1500)
    core: str | None = Field(default=None, max_length=2000)


@router.patch("/memories/profile")
async def patch_profile(body: ProfileIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.directives, body.core, scene=2)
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
    from ..models import ProductEvent

    await s.delete(m)
    s.add(ProductEvent(user_id=user.id, kind="memory_deleted"))  # 只记删了一条，不记内容（看记错的多不多）
    await s.commit()
    return {"ok": True}


MAX_SUBSCRIPTION_CREDITS = 50


class SubscriptionIn(BaseModel):
    template_id: str
    accepted: bool


@router.post("/subscriptions")
async def report_subscription(
    body: SubscriptionIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    """前端 wx.requestSubscribeMessage 返回 accept 时上报：额度 +1（单用户封顶 50，避免异常刷高）。"""
    if body.template_id != get_settings().mp_reminder_template_id:
        raise HTTPException(400, "未知的模板")
    row = await users.credit_row(s, user.id, body.template_id)
    if body.accepted and row.credits < MAX_SUBSCRIPTION_CREDITS:
        row.credits += 1
    await s.commit()
    return {"credits": row.credits, "max_credits": MAX_SUBSCRIPTION_CREDITS}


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
