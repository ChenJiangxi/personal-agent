"""小程序聊天：POST /api/chat 返回 text/event-stream。

事件格式见 docs/api.md。agent 在独立任务里跑，自己开数据库会话，
这样即使前端中途断开，这一轮对话（包括已经设好的提醒）也会完整跑完并存下来。
"""

import asyncio
import hashlib
import json
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .. import db, media
from ..locks import spawn, user_lock
from ..models import Attachment, ChatRequest, Message, Occurrence, Reminder, User
from ..models import Proposal
from ..schemas import attachment_out, message_out, occurrence_out
from ..services import proposals as proposal_svc
from ..services import chat, safety
from .deps import current_user, current_user_id, get_session

log = logging.getLogger(__name__)
router = APIRouter()

BLOCKED_INPUT = safety.BLOCKED_CHAT_INPUT
BLOCKED_OUTPUT = safety.BLOCKED_OUTPUT
HEARTBEAT_SEC = 15  # 流式聊天多久没有新内容就发一次心跳
_STREAM_PUNCT = ("。", "！", "？", "!", "?", "\n")
_STREAM_MIN_FLUSH = 24
_STREAM_MAX_BUF = 100


class ChatIn(BaseModel):
    text: str = Field(default="", max_length=2000)
    attachment_ids: list[int] = Field(default_factory=list, max_length=6)
    client_request_id: str | None = Field(default=None, min_length=8, max_length=64)


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/chat")
async def post_chat(body: ChatIn, user_id: int = Depends(current_user_id)):
    text = body.text.strip()
    if not text and not body.attachment_ids:
        raise HTTPException(400, "消息不能为空")
    att_ids = list(dict.fromkeys(body.attachment_ids))
    request_id = body.client_request_id or uuid.uuid4().hex
    canonical = json.dumps({"text": text, "attachment_ids": att_ids}, ensure_ascii=False, sort_keys=True)
    request_hash = hashlib.sha256(canonical.encode()).hexdigest()
    created = False
    try:
        async with db.session() as s:
            req = (await s.execute(select(ChatRequest).where(
                ChatRequest.user_id == user_id, ChatRequest.client_request_id == request_id
            ))).scalar_one_or_none()
            if req is not None and req.request_hash != request_hash:
                raise HTTPException(409, "同一个请求编号对应了不同内容，请作为新消息发送")
            if req is None:
                req = ChatRequest(user_id=user_id, client_request_id=request_id,
                                  request_hash=request_hash, status="running", events=[])
                s.add(req)
                await s.commit()
                created = True
    except IntegrityError:
        # 两个并发请求同时抢到同一编号：以已经插入的那条为准。
        created = False

    if not created:
        async with db.session() as s:
            req = (await s.execute(select(ChatRequest).where(
                ChatRequest.user_id == user_id, ChatRequest.client_request_id == request_id
            ))).scalar_one_or_none()
        if req is None:
            raise HTTPException(500, "请求登记失败，请稍后再试")
        if req.request_hash != request_hash:
            raise HTTPException(409, "同一个请求编号对应了不同内容，请作为新消息发送")

        async def replay():
            if req.status == "running":
                yield _sse("pending", {"message": "原请求还在处理，没有重复发送。稍后刷新聊天即可同步。",
                                       "client_request_id": request_id})
                return
            events = list(req.events or [])
            ended = any(e.get("event") in ("done", "error") for e in events)
            if req.status == "failed" and not ended:
                # 中途被打断（如关服务时取消）：记录里只有半截回复，补一个明确的失败结尾
                events.append({"event": "error", "data": {
                    "message": req.error or "上次请求中断，请核对聊天记录后再决定", "final": True}})
            for evt in events:
                yield _sse(evt["event"], evt["data"])

        return StreamingResponse(replay(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    queue: asyncio.Queue[str | None] = asyncio.Queue()
    recorded: list[dict] = []

    async def work():
        asked_id = None
        reply_id = None
        # 默认按失败记；只有 done 事件真正发出去后才改成 done。被取消（CancelledError）时也不会记成成功
        final_status = "failed"
        final_error = "处理中断，请核对聊天记录后再决定是否重新发送"

        async def emit(event: str, data: dict):
            recorded.append({"event": event, "data": data})
            await queue.put(_sse(event, data))

        try:
            # 先拿锁再开会话：同一个人连发几条时，排队等锁的那几条不占数据库连接
            async with user_lock(user_id), db.session() as s:
                u = await s.get(User, user_id)
                if u is not None:
                    atts = []
                    if att_ids:
                        rows = (
                            await s.execute(
                                select(Attachment).where(Attachment.id.in_(att_ids), Attachment.user_id == user_id)
                            )
                        ).scalars().all()
                        if len(rows) != len(att_ids):
                            raise ValueError("有附件不存在或不属于这个账号")
                        from ..services import membership

                        if await membership.quota_used_up(s, u):
                            rows = []  # 今天的条数已用完：不再花钱识图、读文件，chat.handle 会直接回上限提示
                        atts = sorted(rows, key=lambda a: att_ids.index(a.id))
                        if any(a.sec_status == "risky" for a in atts):
                            await emit("blocked", {"text": BLOCKED_INPUT})
                            await emit("done", {"message_id": None, "user_message_id": None, "text": BLOCKED_INPUT})
                            final_status, final_error = "done", ""
                            return
                        for a in atts:
                            if not a.text:
                                tip = "正在看你发的图…" if a.kind == "image" else f"正在读「{a.name[:12]}」…"
                                await emit("status", {"text": tip})
                                a.text = await media.extract(a)
                        await s.commit()
                    check_text = "\n".join([text] + [a.text for a in atts]).strip()
                    in_ok, in_reason = await safety.check_text(u, check_text, scene=2)
                    if not in_ok:
                        msg = safety.UNAVAILABLE_INPUT if in_reason == "wechat_unavailable" else BLOCKED_INPUT
                        await emit("blocked", {"text": msg})
                        await emit("done", {"message_id": None, "user_message_id": None, "text": msg})
                        final_status, final_error = "done", ""
                        return

                    # 分段前置缓冲审核：逐段先过独立本地守卫 + 微信 msgSecCheck v2，通过后再推给前端，
                    # 避免违规文本先上屏再撤回。
                    buf = ""
                    stream_blocked = False

                    async def flush_buf(*, force: bool = False):
                        nonlocal buf, stream_blocked
                        if stream_blocked or not buf:
                            return
                        if not force:
                            if len(buf) < _STREAM_MAX_BUF and not (len(buf) >= _STREAM_MIN_FLUSH and any(p in buf for p in _STREAM_PUNCT)):
                                return
                        piece = buf
                        buf = ""
                        ok, _reason = await safety.check_ai_output(u, piece, scene=2)
                        if not ok:
                            stream_blocked = True
                            await emit("blocked", {"text": BLOCKED_OUTPUT})
                            return
                        await emit("delta", {"text": piece})

                    async def on_delta(t: str):
                        nonlocal buf
                        if stream_blocked or not t:
                            return
                        buf += t
                        if safety.check_local(buf) == "risky":
                            await flush_buf(force=True)
                            return
                        await flush_buf(force=False)

                    async def on_action(a: dict):
                        await emit("action", a)

                    async def on_status(t: str):
                        await emit("status", {"text": t})

                    async def on_reset(t: str):
                        nonlocal buf, stream_blocked
                        buf = ""
                        if t:
                            ok, _reason = await safety.check_ai_output(u, t, scene=2)
                            if not ok:
                                stream_blocked = True
                                await emit("blocked", {"text": BLOCKED_OUTPUT})
                                return
                        stream_blocked = False
                        await emit("reset", {"text": t})

                    _result, asked, reply = await chat.handle(
                        s, u, text, "mp", on_delta=on_delta, on_action=on_action, attachments=atts, on_status=on_status,
                        on_reset=on_reset,
                    )
                    asked_id, reply_id = asked.id, reply.id
                    final = reply.text
                    out_ok, _out_reason = (False, "stream_blocked") if stream_blocked else await safety.check_ai_output(u, final, scene=2)
                    if not out_ok:
                        await chat.replace_reply(s, reply, BLOCKED_OUTPUT)
                        final = BLOCKED_OUTPUT
                        if not stream_blocked:
                            await emit("blocked", {"text": final})
                    else:
                        await flush_buf(force=True)
                        if stream_blocked:
                            await chat.replace_reply(s, reply, BLOCKED_OUTPUT)
                            final = BLOCKED_OUTPUT
                    await emit("done", {"message_id": reply.id, "user_message_id": asked.id, "text": final})
                    final_status, final_error = "done", ""
        except Exception:  # noqa: BLE001
            log.exception("小程序聊天出错 user=%s", user_id)
            # final=True：服务端这次已经结束了，用户决定重发时要换新的请求编号
            await emit("error", {"message": final_error, "final": True})
        finally:
            try:
                async with db.session() as s:
                    saved = (await s.execute(select(ChatRequest).where(
                        ChatRequest.user_id == user_id, ChatRequest.client_request_id == request_id
                    ))).scalar_one_or_none()
                    if saved is not None:
                        saved.status = final_status
                        saved.events = recorded
                        saved.user_message_id = asked_id
                        saved.reply_message_id = reply_id
                        saved.error = final_error
                        await s.commit()
            except Exception:  # noqa: BLE001
                log.exception("保存聊天去重结果失败 user=%s", user_id)
            await queue.put(None)

    spawn(work(), name=f"mp-chat:{user_id}:{request_id}")

    async def stream():
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SEC)
            except TimeoutError:
                # 模型或工具还在跑：发一行 SSE 注释当心跳，客户端和中间的代理都知道连接还活着（小程序端会忽略注释行）
                yield ": ping\n\n"
                continue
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
