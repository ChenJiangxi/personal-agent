from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Memory, User
from ..schemas import memory_out
from ..services import users
from .deps import current_user, get_session

router = APIRouter()


@router.get("/memories")
async def list_memories(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    rows = (
        await s.execute(select(Memory).where(Memory.user_id == user.id).order_by(Memory.updated_at.desc()))
    ).scalars().all()
    return {"items": [memory_out(m, user.timezone) for m in rows]}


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
