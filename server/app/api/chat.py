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

from .. import db, media
from ..locks import spawn, user_lock
from ..models import Attachment, Message, Occurrence, Reminder, User
from ..models import Proposal
from ..schemas import attachment_out, message_out, occurrence_out
from ..services import proposals as proposal_svc
from ..services import chat
from ..wechat import mp
from .deps import current_user, get_session

log = logging.getLogger(__name__)
router = APIRouter()

BLOCKED_INPUT = "这条消息我没法处理，换个说法试试？"
BLOCKED_OUTPUT = "这个问题我回答不了，换个话题吧。"


class ChatIn(BaseModel):
    text: str = Field(default="", max_length=2000)
    attachment_ids: list[int] = Field(default_factory=list, max_length=6)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/chat")
async def post_chat(body: ChatIn, user: User = Depends(current_user)):
    text = body.text.strip()
    if not text and not body.attachment_ids:
        raise HTTPException(400, "消息不能为空")
    user_id = user.id
    att_ids = list(dict.fromkeys(body.attachment_ids))
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def work():
        try:
            async with db.session() as s:
                u = await s.get(User, user_id)
                async with user_lock(user_id):
                    await s.refresh(u)
                    atts = []
                    if att_ids:
                        rows = (
                            await s.execute(
                                select(Attachment).where(Attachment.id.in_(att_ids), Attachment.user_id == user_id)
                            )
                        ).scalars().all()
                        atts = sorted(rows, key=lambda a: att_ids.index(a.id))
                        for a in atts:
                            if not a.text:
                                tip = "正在看你发的图…" if a.kind == "image" else f"正在读「{a.name[:12]}」…"
                                await queue.put(_sse("status", {"text": tip}))
                                a.text = await media.extract(a)
                        await s.commit()
                    check_text = "\n".join([text] + [a.text for a in atts]).strip()
                    if u.mp_openid and await mp.msg_sec_check(u.mp_openid, check_text) == "risky":
                        await queue.put(_sse("blocked", {"text": BLOCKED_INPUT}))
                        await queue.put(_sse("done", {"message_id": None, "user_message_id": None, "text": BLOCKED_INPUT}))
                        return

                    async def on_delta(t: str):
                        await queue.put(_sse("delta", {"text": t}))

                    async def on_action(a: dict):
                        await queue.put(_sse("action", a))

                    async def on_status(t: str):
                        await queue.put(_sse("status", {"text": t}))

                    _result, asked, reply = await chat.handle(
                        s, u, text, "mp", on_delta=on_delta, on_action=on_action, attachments=atts, on_status=on_status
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
    att_ids = {i for m in rows for i in (m.attachment_ids or [])}
    atts: dict[int, dict] = {}
    if att_ids:
        found = (
            await s.execute(select(Attachment).where(Attachment.id.in_(att_ids), Attachment.user_id == user.id))
        ).scalars().all()
        atts = {a.id: attachment_out(a) for a in found}
    prop_ids = {
        (a.get("proposal") or {}).get("id")
        for m in rows for a in (m.actions or []) if a.get("type") in ("proposal_created", "proposal_decided")
    } - {None}
    props = {}
    if prop_ids:
        found = (
            await s.execute(select(Proposal).where(Proposal.id.in_(prop_ids), Proposal.user_id == user.id))
        ).scalars().all()
        props = {p.id: proposal_svc.proposal_out(p, user.timezone) for p in found}
    # 目标和文档之后可能在别处改过（勾了步骤、改了正文），历史里的卡片换成当前状态
    from ..models import Document, Goal
    from ..services import docs as docs_svc
    from ..services import goals as goals_svc

    def ids(key):
        return {(a.get(key) or {}).get("id") for m in rows for a in (m.actions or []) if key in a} - {None}

    goal_map, doc_map, item_map, att_map = {}, {}, {}, {}
    if vids := ids("item"):
        from ..models import SavedItem
        from ..services import saved as saved_svc

        found_items = (await s.execute(select(SavedItem).where(SavedItem.id.in_(vids), SavedItem.user_id == user.id))).scalars().all()
        item_map = {o["id"]: o for o in await saved_svc.out_many(s, user, list(found_items))}
    # 代码卡片的图和文件、浏览器卡片的截图也是附件
    aids = ids("attachment") | ids("screenshot") | {
        x.get("id") for m in rows for a in (m.actions or []) for k in ("images", "files")
        for x in (a.get(k) or []) if isinstance(x, dict)} - {None}
    auto_map = {}
    if auto_ids := ids("automation"):
        from ..models import Automation
        from ..services import automations as auto_svc

        found_auto = (await s.execute(select(Automation).where(Automation.id.in_(auto_ids),
                                                               Automation.user_id == user.id))).scalars().all()
        last = await auto_svc.last_runs(s, [a.id for a in found_auto])
        auto_map = {a.id: auto_svc.automation_out(a, user.timezone, last.get(a.id)) for a in found_auto}
    if aids:
        # 图片链接是 1 小时有效的签名链接，重新加载时要换新的
        for a in (await s.execute(select(Attachment).where(Attachment.id.in_(aids), Attachment.user_id == user.id))).scalars():
            att_map[a.id] = attachment_out(a)
    if gids := ids("goal"):
        for g in (await s.execute(select(Goal).where(Goal.id.in_(gids), Goal.user_id == user.id))).scalars():
            goal_map[g.id] = await goals_svc.goal_out(s, user, g)
    if dids := ids("doc"):
        for d in (await s.execute(select(Document).where(Document.id.in_(dids), Document.user_id == user.id))).scalars():
            doc_map[d.id] = docs_svc.doc_out(d, user.timezone)

    def fresh(a: dict) -> dict:
        for key, found in (("proposal", props), ("goal", goal_map), ("doc", doc_map), ("item", item_map),
                           ("attachment", att_map), ("screenshot", att_map)):
            if key in a and a.get(key):
                a = {**a, key: found.get((a.get(key) or {}).get("id"), a.get(key))}
        for key in ("images", "files"):
            if isinstance(a.get(key), list):
                a = {**a, key: [att_map.get(x.get("id"), x) if isinstance(x, dict) else x for x in a[key]]}
        if a.get("type") in ("automation_created", "automation_updated") and a.get("automation"):
            a = {**a, "automation": auto_map.get(a["automation"].get("id"), a["automation"])}
        return a

    items = []
    for m in rows:
        out = message_out(
            m, user.timezone, occs.get(m.occurrence_id), [atts[i] for i in (m.attachment_ids or []) if i in atts]
        )
        out["actions"] = [fresh(a) for a in out["actions"]]
        if any(a.get("type") == "automation_ran" for a in out["actions"]):
            from .. import media

            out["actions"] = await media.resign(s, user.id, out["actions"])
        items.append(out)
    return {"items": items, "has_more": has_more}
