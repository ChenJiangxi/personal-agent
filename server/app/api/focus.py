"""专注：开始、结束、接着上次的。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import FocusSession, User
from ..services import focus, records, safety
from .deps import current_user, get_session

router = APIRouter()


class FocusIn(BaseModel):
    minutes: int = Field(ge=focus.MIN_MIN, le=focus.MAX_MIN)
    item_id: int | None = None
    title: str = Field(default="", max_length=200)


@router.post("/focus")
async def start(body: FocusIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.title, scene=2)
    try:
        f = await focus.start(s, user, minutes=body.minutes, item_id=body.item_id, title=body.title)
    except ValueError as e:
        raise HTTPException(404, str(e)) from None
    await s.commit()
    return focus.session_out(f, user.timezone)


@router.get("/focus/current")
async def current(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    f = await focus.current(s, user)
    return {"session": focus.session_out(f, user.timezone) if f else None}


class FinishIn(BaseModel):
    cancelled: bool = False
    done_item: bool = False


@router.post("/focus/{fid}/finish")
async def finish(fid: int, body: FinishIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    f = await s.get(FocusSession, fid)
    if f is None or f.user_id != user.id:
        raise HTTPException(404, "找不到这次专注")
    item = await focus.finish(s, user, f, cancelled=body.cancelled, done_item=body.done_item)
    await s.commit()
    return {"session": focus.session_out(f, user.timezone),
            "item": records.list_item_out(item, user.timezone) if item else None}
