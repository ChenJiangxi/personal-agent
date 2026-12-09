"""早报、它想到的、回顾。"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..services import briefing, ideas, insights, tasks
from ..timeutil import utcnow
from .deps import current_user, get_session

router = APIRouter()


@router.get("/briefing/today")
async def get_briefing(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from ..services import membership

    if not membership.is_member(user):
        return {"briefing": None, "member_only": True}  # 早报只给会员；打开首页也不当场生成
    b = await briefing.today(s, user)
    if b is None and briefing.due_now(user):
        # 到了时间还没生成（后台还没轮到）：当场生成，不推送。加锁，免得同时打开两次各生成一份
        from ..locks import user_lock

        async with user_lock(user.id):
            b = await briefing.today(s, user)
            if b is None:
                from .. import tracing

                async with tracing.trace("briefing", user.id, "打开时当场生成"):
                    b = await briefing.build(s, user, refresh_topics=False)
                await s.commit()
    if b is None or not user.briefing_enabled:
        return {"briefing": None}
    return {"briefing": briefing.briefing_out(b, user.timezone)}


@router.post("/briefing/today/read")
async def read_briefing(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    b = await briefing.today(s, user)
    if b is not None:
        briefing.mark_read(b)
        await s.commit()
    return {"ok": True}


@router.get("/ideas")
async def list_ideas(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    rows = await ideas.pending(s, user)
    await s.commit()
    return {"items": [ideas.idea_out(i, user.timezone) for i in rows]}


async def _idea(s, user, idea_id):
    try:
        i = await ideas.get_own(s, user, idea_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    if i.status != "new":
        raise HTTPException(400, "这个点子已经处理过了")
    return i


@router.post("/ideas/{idea_id}/accept")
async def accept_idea(idea_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from sqlalchemy import func, select, update

    from ..models import Idea, Task

    i = await _idea(s, user, idea_id)
    if i.kind == "task":
        running = (await s.execute(select(func.count()).select_from(Task).where(
            Task.user_id == user.id, Task.status.in_(("queued", "running"))))).scalar_one()
        if running >= 3:
            raise HTTPException(400, "后台已经有 3 件事在办，等办完一件再加")
    # 双击或重试时只算一次：只有还是 new 的那一次能改成 accepted
    res = await s.execute(update(Idea).where(Idea.id == i.id, Idea.status == "new")
                          .values(status="accepted", decided_at=utcnow()))
    if res.rowcount != 1:
        await s.rollback()
        raise HTTPException(400, "这个点子已经处理过了")
    if i.kind == "task":
        from ..services import activities, membership

        if not membership.is_member(user):
            await s.rollback()
            raise HTTPException(403, "放到后台办是会员功能，开通会员后就能用")

        try:
            t = await tasks.create(s, user, i.prompt)
        except ValueError as e:
            await s.rollback()
            raise HTTPException(400, str(e)) from None
        out = tasks.task_out(t, user.timezone)
        await activities.record(s, user, {"type": "task_started", "task": out})
        await s.commit()
        return {"task": out}
    await s.commit()
    return {"chat_text": i.prompt}


@router.post("/ideas/{idea_id}/dismiss")
async def dismiss_idea(idea_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    i = await _idea(s, user, idea_id)
    i.status, i.decided_at = "dismissed", utcnow()
    await s.commit()
    return {"ok": True}


@router.post("/ideas/refresh")
async def refresh_ideas(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from .. import tracing

    async with tracing.trace("ideas", user.id, "换一批"):
        rows = await ideas.generate(s, user)  # 6 小时内想过就直接返回原来的
    await s.commit()
    return {"items": [ideas.idea_out(i, user.timezone) for i in rows]}


@router.get("/insights/heatmap")
async def get_heatmap(month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
                      user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    if month and not 1 <= int(month[5:]) <= 12:
        raise HTTPException(400, "月份不对")
    return await insights.heatmap(s, user, month)


@router.get("/insights")
async def get_insights(range: str = Query(default="week", pattern="^(week|month)$"),  # noqa: A002
                       user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return await insights.build(s, user, range)
