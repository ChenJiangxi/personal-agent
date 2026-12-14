"""目标和步骤：小程序里看进度、勾步骤、加减步骤、标完成或放弃。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import GoalStep, User
from ..services import goals, safety
from .deps import current_user, get_session

router = APIRouter()


async def _goal(s, user, goal_id):
    try:
        return await goals.get_own(s, user, goal_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


async def _step(s, g, step_id) -> GoalStep:
    st = await s.get(GoalStep, step_id)
    if st is None or st.goal_id != g.id:
        raise HTTPException(404, "找不到这一步")
    return st


@router.get("/goals")
async def list_goals(status: str = "active", user: User = Depends(current_user),
                     s: AsyncSession = Depends(get_session)):
    if status not in ("active", "done", "dropped", "all"):
        raise HTTPException(400, "status 只能是 active / done / dropped / all")
    return {"items": [await goals.goal_out(s, user, g) for g in await goals.list_goals(s, user, status)]}


@router.get("/goals/{goal_id}")
async def get_goal(goal_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return await goals.goal_out(s, user, await _goal(s, user, goal_id))


class GoalPatch(BaseModel):
    title: str | None = Field(default=None, max_length=100)
    why: str | None = Field(default=None, max_length=500)
    target_date: str | None = None
    status: str | None = None
    checkin_days: int | None = Field(default=None, ge=0, le=30)
    note: str | None = Field(default=None, max_length=500)


@router.patch("/goals/{goal_id}")
async def patch_goal(goal_id: int, body: GoalPatch, user: User = Depends(current_user),
                     s: AsyncSession = Depends(get_session)):
    g = await _goal(s, user, goal_id)
    await safety.enforce_user_text(user, body.title, body.why, body.note, scene=2)
    fields = body.model_fields_set
    try:
        if "title" in fields and body.title and body.title.strip():
            g.title = body.title.strip()
        if "why" in fields:
            g.why = (body.why or "").strip()
        if "target_date" in fields:
            g.target_date = goals.parse_day(body.target_date)
        if "checkin_days" in fields and body.checkin_days is not None:
            g.checkin_days = body.checkin_days
        if "note" in fields:
            g.note = (body.note or "").strip()
        if "status" in fields and body.status:
            goals.set_status(g, body.status)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    goals.touch(g)
    await s.commit()
    return await goals.goal_out(s, user, g)


@router.delete("/goals/{goal_id}")
async def delete_goal(goal_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _goal(s, user, goal_id))
    await s.commit()
    return {"ok": True}


class StepIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    due: str | None = None


@router.post("/goals/{goal_id}/steps")
async def add_step(goal_id: int, body: StepIn, user: User = Depends(current_user),
                   s: AsyncSession = Depends(get_session)):
    g = await _goal(s, user, goal_id)
    await safety.enforce_user_text(user, body.title, scene=2)
    try:
        await goals.add_step(s, user, g, body.title, body.due)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return await goals.goal_out(s, user, g)


class StepPatch(BaseModel):
    done: bool | None = None
    title: str | None = Field(default=None, max_length=200)
    due: str | None = None


@router.patch("/goals/{goal_id}/steps/{step_id}")
async def patch_step(goal_id: int, step_id: int, body: StepPatch, user: User = Depends(current_user),
                     s: AsyncSession = Depends(get_session)):
    g = await _goal(s, user, goal_id)
    st = await _step(s, g, step_id)
    await safety.enforce_user_text(user, body.title, scene=2)
    fields = body.model_fields_set
    try:
        if "done" in fields and body.done is not None:
            goals.set_step_done(g, st, body.done)
        if "title" in fields and body.title and body.title.strip():
            st.title = body.title.strip()
        if "due" in fields:
            st.due = goals.parse_day(body.due)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    goals.touch(g)
    await s.commit()
    return await goals.goal_out(s, user, g)


@router.delete("/goals/{goal_id}/steps/{step_id}")
async def delete_step(goal_id: int, step_id: int, user: User = Depends(current_user),
                      s: AsyncSession = Depends(get_session)):
    g = await _goal(s, user, goal_id)
    await s.delete(await _step(s, g, step_id))
    goals.touch(g)
    await s.commit()
    return await goals.goal_out(s, user, g)


@router.post("/goals/{goal_id}/unstick")
async def unstick_goal(goal_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    """卡住了：后台查资料、想下一小步，结果（带确认卡片）发到聊天里。会员功能，10 分钟内只能要一次。"""
    from datetime import timedelta

    from ..agent import unstick
    from ..locks import spawn
    from ..models import Goal
    from ..services import membership
    from ..timeutil import utcnow

    g = await s.get(Goal, goal_id)
    if g is None or g.user_id != user.id or g.status != "active":
        raise HTTPException(404, "找不到这个目标")
    if not membership.is_member(user):
        raise HTTPException(403, "让它查资料、想下一步是会员功能")
    if g.last_checkin_at and utcnow() - g.last_checkin_at < timedelta(minutes=10):
        raise HTTPException(429, "刚想过一次，去聊天里看看；过几分钟再点")
    g.last_checkin_at = utcnow()
    await s.commit()
    spawn(unstick.run_and_deliver(user.id, g.id, "用户说卡住了，想要下一步"), name=f"unstick:{g.id}")
    return {"ok": True}
