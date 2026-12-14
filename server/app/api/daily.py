"""第十二批的接口：微信运动、日记、关注的话题、导出和注销。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..services import account, journal, safety, topics, werun
from .deps import current_user, get_session

router = APIRouter()


# ---------- 微信运动 ----------


class WeRunIn(BaseModel):
    code: str = Field(min_length=1, max_length=200)
    encrypted_data: str = Field(min_length=1, max_length=20000)
    iv: str = Field(min_length=1, max_length=100)


@router.post("/werun")
async def sync_werun(body: WeRunIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    try:
        out = await werun.sync(s, user, body.code, body.encrypted_data, body.iv)
    except werun.WeRunError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return out


@router.get("/steps")
async def get_steps(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return await werun.steps_out(s, user)


# ---------- 日记 ----------


@router.get("/journal")
async def list_journal(before: str | None = None, limit: int = 30, user: User = Depends(current_user),
                       s: AsyncSession = Depends(get_session)):
    limit = max(1, min(60, limit))
    rows, more = await journal.list_entries(s, user, before, limit)
    today_day = journal.today_str(user)
    today = await journal.get_day(s, user, today_day)
    return {"items": [journal.entry_out(e, user.timezone) for e in rows], "has_more": more,
            "today": journal.entry_out(today, user.timezone) if today else None,
            "today_day": today_day}


class JournalIn(BaseModel):
    mood: int | None = Field(default=None, ge=1, le=5)
    text: str | None = Field(default=None, max_length=4000)


@router.put("/journal/{day}")
async def put_journal(day: str, body: JournalIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    fields = body.model_fields_set
    if "text" in fields and body.text:
        await safety.enforce_user_text(user, body.text, scene=2)
    try:
        e = await journal.save_from_page(s, user, day, text=body.text if "text" in fields else None,
                                         mood=body.mood if "mood" in fields else "__keep__")
    except ValueError as ex:
        raise HTTPException(400, str(ex)) from None
    await s.commit()
    return journal.entry_out(e, user.timezone)


@router.delete("/journal/{day}")
async def delete_journal(day: str, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    e = await journal.get_day(s, user, day)
    if e is not None:
        await s.delete(e)
        await s.commit()
    return {"ok": True}


# ---------- 关注的话题 ----------


@router.get("/topics")
async def list_topics(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return {"items": [topics.topic_out(t, user.timezone) for t in await topics.list_for(s, user)],
            "examples": topics.EXAMPLES}


class TopicIn(BaseModel):
    title: str = Field(min_length=1, max_length=40)
    query: str | None = Field(default=None, max_length=200)


class TopicPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=40)
    query: str | None = Field(default=None, max_length=200)
    enabled: bool | None = None


async def _topic(s, user, tid):
    try:
        return await topics.get_own(s, user, tid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


@router.post("/topics")
async def create_topic(body: TopicIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from ..services import membership

    if not membership.is_member(user):
        raise HTTPException(403, "关注的话题是会员功能，开通会员后每天早上替你查一遍")
    await safety.enforce_user_text(user, body.title, body.query, scene=2)
    try:
        t = await topics.create(s, user, body.title, body.query or "")
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return topics.topic_out(t, user.timezone)


@router.patch("/topics/{tid}")
async def patch_topic(tid: int, body: TopicPatch, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    t = await _topic(s, user, tid)
    await safety.enforce_user_text(user, body.title, body.query, scene=2)
    if body.title is not None:
        t.title = body.title.strip()[:40] or t.title
    if body.query is not None:
        t.query = body.query.strip()[:200] or t.title
        t.seen_urls = []  # 换了关键词，以前给过的不再算数
    if body.enabled is not None:
        t.enabled = body.enabled
    await s.commit()
    return topics.topic_out(t, user.timezone)


@router.delete("/topics/{tid}")
async def delete_topic(tid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _topic(s, user, tid))
    await s.commit()
    return {"ok": True}


@router.post("/topics/{tid}/refresh")
async def refresh_topic(tid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from ..services import membership

    if not membership.is_member(user):
        raise HTTPException(403, "关注的话题是会员功能，开通会员后每天早上替你查一遍")
    from .. import tracing

    t = await _topic(s, user, tid)
    try:
        async with tracing.trace("topic", user.id, t.title):
            await topics.refresh_manual(s, user, t)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except Exception:  # noqa: BLE001  模型或搜索出错：这次算查过了（1 小时后再试）
        import logging

        logging.getLogger(__name__).warning("用户 %s 手动查话题出错", user.id, exc_info=True)
        raise HTTPException(503, "这次没查成，过一会儿再试") from None
    await s.commit()
    return topics.topic_out(t, user.timezone)


# ---------- 导出和注销 ----------


@router.get("/me/export")
async def export_me(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    import os

    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask

    if not account.export_allowed(user.id):
        raise HTTPException(429, "刚导出过，10 分钟后再试")
    path = await account.export_zip(s, user)
    return FileResponse(path, media_type="application/zip", filename="my-data.zip",
                        background=BackgroundTask(os.unlink, path))  # 发完就删临时文件


class DeleteIn(BaseModel):
    confirm: str


@router.post("/me/delete")
async def delete_me(body: DeleteIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from ..locks import user_lock

    if body.confirm.strip() != "注销":
        raise HTTPException(400, "请输入「注销」两个字确认")
    async with user_lock(user.id):  # 等正在进行的对话、后台作业结束再删
        paths = await account.delete_user(s, user)
        await s.commit()
    n = account.remove_files(paths)
    import logging

    logging.getLogger(__name__).info("用户 %s 注销了账号，删了 %s 个文件", user.id, n)
    return {"ok": True}
