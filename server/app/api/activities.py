"""记事柴做过的事：列表和撤销。"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Activity, User
from ..services import activities
from .deps import current_user, get_session

router = APIRouter()


@router.get("/activities")
async def list_activities(
    before_id: int | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session),
):
    q = select(Activity).where(Activity.user_id == user.id)
    if before_id:
        q = q.where(Activity.id < before_id)
    rows = (await s.execute(q.order_by(Activity.id.desc()).limit(limit + 1))).scalars().all()
    return {
        "items": [activities.activity_out(a, user.timezone) for a in rows[:limit]],
        "has_more": len(rows) > limit,
    }


@router.post("/activities/{aid}/undo")
async def undo(aid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    a = await s.get(Activity, aid)
    if a is None or a.user_id != user.id:
        raise HTTPException(404, "找不到这条记录")
    try:
        await activities.undo(s, user, a)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return {"activity": activities.activity_out(a, user.timezone)}
