"""确认卡片：用户在小程序里点「好，办吧」或「不用」。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ..locks import user_lock
from ..models import Proposal, User
from ..services import proposals
from .deps import current_user, get_session

router = APIRouter()


class ApproveIn(BaseModel):
    indexes: list[int] | None = None


async def _own(s: AsyncSession, user: User, pid: int) -> Proposal:
    p = await s.get(Proposal, pid)
    if p is None or p.user_id != user.id:
        raise HTTPException(404, "找不到这张卡片")
    return p


@router.post("/proposals/{pid}/approve")
async def approve(pid: int, body: ApproveIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    async with user_lock(user.id):  # 和聊天、提醒引擎互斥，避免同一张卡片被办两次
        p = await _own(s, user, pid)
        try:
            actions = await proposals.decide(s, user, p, True, body.indexes)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        await s.refresh(p)
        return {"proposal": proposals.proposal_out(p, user.timezone), "actions": actions}


@router.post("/proposals/{pid}/reject")
async def reject(pid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    async with user_lock(user.id):
        p = await _own(s, user, pid)
        try:
            await proposals.decide(s, user, p, False)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        await s.commit()
        return {"proposal": proposals.proposal_out(p, user.timezone)}
