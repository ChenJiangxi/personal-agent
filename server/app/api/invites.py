"""帮家人设提醒：查看、接受邀请，列出我发出的。"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Invite, User
from ..schemas import reminder_out
from ..services import invites
from .deps import current_user, get_session

router = APIRouter()


@router.get("/invites")
async def my_invites(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    rows = (
        await s.execute(select(Invite).where(Invite.from_user_id == user.id).order_by(Invite.created_at.desc()).limit(50))
    ).scalars().all()
    return {"items": [await invites.invite_out(s, i, user) for i in rows]}


async def _get(s: AsyncSession, token: str) -> Invite:
    inv = (await s.execute(select(Invite).where(Invite.token == token))).scalar_one_or_none()
    if inv is None:
        raise HTTPException(404, "这个邀请不存在")
    return inv


@router.get("/invites/{token}")
async def get_invite(token: str, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return await invites.invite_out(s, await _get(s, token), user)


@router.post("/invites/{token}/accept")
async def accept_invite(token: str, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    inv = await _get(s, token)
    try:
        r = await invites.accept(s, inv, user)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return {"reminder": reminder_out(r)}
