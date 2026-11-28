"""小程序聊天：POST /api/chat 返回 text/event-stream。

事件格式见 docs/api.md。agent 在独立任务里跑，自己开数据库会话，
这样即使前端中途断开，这一轮对话（包括已经设好的提醒）也会完整跑完并存下来。
"""

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import db
from ..locks import spawn, user_lock
from ..models import Message, Occurrence, Reminder, User
from ..schemas import message_out, occurrence_out
from ..services import chat
from ..wechat import mp
from .deps import current_user, get_session

log = logging.getLogger(__name__)
router = APIRouter()

BLOCKED_INPUT = "这条消息我没法处理，换个说法试试？"
BLOCKED_OUTPUT = "这个问题我回答不了，换个话题吧。"


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/chat")
async def post_chat(body: ChatIn, user: User = Depends(current_user)):
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "消息不能为空")
    user_id = user.id
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def work():
        try:
            async with db.session() as s:
                u = await s.get(User, user_id)
                async with user_lock(user_id):
                    await s.refresh(u)
                    if u.mp_openid and await mp.msg_sec_check(u.mp_openid, text) == "risky":
                        await queue.put(_sse("blocked", {"text": BLOCKED_INPUT}))
                        await queue.put(_sse("done", {"message_id": None, "user_message_id": None, "text": BLOCKED_INPUT}))
                        return

                    async def on_delta(t: str):
                        await queue.put(_sse("delta", {"text": t}))

                    async def on_action(a: dict):
                        await queue.put(_sse("action", a))

                    _result, asked, reply = await chat.handle(
                        s, u, text, "mp", on_delta=on_delta, on_action=on_action
                    )
                    final = reply.text
                    if u.mp_openid and await mp.msg_sec_check(u.mp_openid, final) == "risky":
                        await chat.replace_reply(s, reply, BLOCKED_OUTPUT)
                        final = BLOCKED_OUTPUT
                        await queue.put(_sse("blocked", {"text": final}))
                    await queue.put(
                        _sse("done", {"message_id": reply.id, "user_message_id": asked.id, "text": final})
                    )
        except Exception:  # noqa: BLE001
            log.exception("小程序聊天出错 user=%s", user_id)
            await queue.put(_sse("error", {"message": "出了点问题，稍后再试"}))
        finally:
            await queue.put(None)

    spawn(work(), name=f"mp-chat:{user_id}")

    async def stream():
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/messages")
async def list_messages(
    before_id: int | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session),
):
    q = select(Message).where(Message.user_id == user.id)
    if before_id:
        q = q.where(Message.id < before_id)
    rows = (await s.execute(q.order_by(Message.id.desc()).limit(limit + 1))).scalars().all()
    has_more = len(rows) > limit
    rows = list(reversed(rows[:limit]))
    occ_ids = {m.occurrence_id for m in rows if m.occurrence_id}
    occs: dict[int, dict] = {}
    if occ_ids:
        pairs = (
            await s.execute(
                select(Occurrence, Reminder)
                .join(Reminder, Reminder.id == Occurrence.reminder_id)
                .where(Occurrence.id.in_(occ_ids), Occurrence.user_id == user.id)
            )
        ).all()
        occs = {o.id: occurrence_out(o, r, user.timezone) for o, r in pairs}
    return {
        "items": [message_out(m, user.timezone, occs.get(m.occurrence_id)) for m in rows],
        "has_more": has_more,
    }
