"""给微信「小程序 AI 开发模式」的 SKILL 调的接口（miniprogram/skills/*/index.js 用 wx.request 调这里）。

小微（微信自带的 AI）在聊天里替用户调我们的 SKILL：设提醒、看今天的安排、记清单、记账，或者整句话交给记事柴办。
常用的几件事走固定接口（结果稳定、快）；其余的交给 /skill/ask，由记事柴的 agent 处理，结果也记进和记事柴的聊天记录。
登录和小程序页面一样用 Bearer token；改数据走 tools.execute，和聊天里一样记进「做过的事」、能撤销。
"""

import builtins
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..agent import tools
from ..locks import user_lock
from ..models import Reminder, User
from ..services import safety
from ..timeutil import human_time
from .deps import current_user, get_session

router = APIRouter(prefix="/skill")


async def _exec(s: AsyncSession, user: User, name: str, args: dict) -> tuple[dict, dict | None]:
    async with user_lock(user.id):
        result, action = await tools.execute(s, user, name, json.dumps(args, ensure_ascii=False))
    if not result.get("ok", True):
        raise HTTPException(400, result.get("error") or "没办成")
    return result, action


class AskIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/ask")
async def ask(body: AskIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from ..services import chat

    text = body.text.strip()
    # 和小程序聊天一样，进出都过内容安全检查
    in_ok, in_reason = await safety.check_text(user, text, scene=2)
    if not in_ok:
        msg = safety.UNAVAILABLE_INPUT if in_reason == "wechat_unavailable" else safety.BLOCKED_CHAT_INPUT
        return {"text": msg, "actions": [], "page": "pages/chat/index"}
    async with user_lock(user.id):
        result, _asked, reply = await chat.handle(s, user, text, "mp")
        final = result.text
        out_ok, _out_reason = await safety.check_ai_output(user, final, scene=2)
        if not out_ok:
            await chat.replace_reply(s, reply, safety.BLOCKED_OUTPUT)
            final = safety.BLOCKED_OUTPUT
            result.actions = []
    kinds = [a.get("type") for a in result.actions or [] if a.get("type") != "memories_used"]
    return {"text": final, "actions": kinds, "page": "pages/chat/index"}


class ReminderIn(BaseModel):
    title: str = Field(min_length=1, max_length=60)
    at: str | None = Field(default=None, max_length=16, description="YYYY-MM-DD HH:MM")
    repeat: dict | None = None
    note: str = Field(default="", max_length=200)


@router.post("/reminder")
async def reminder(body: ReminderIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.title, body.note, scene=2)
    args = {"title": body.title, "note": body.note}
    if body.repeat:
        args["repeat"] = body.repeat
    elif body.at:
        args["at"] = body.at
    else:
        raise HTTPException(400, "要有时间：at（一次性）或 repeat（重复）")
    result, action = await _exec(s, user, "create_reminder", args)
    return {"text": f"设好了：{body.title}，{result.get('rule')}，下次 {result.get('next')}",
            "reminder_id": result.get("reminder_id"), "page": "pages/board/index"}


@router.get("/agenda")
async def agenda(days: int = 1, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from datetime import timedelta

    from ..timeutil import local_to_utc, now_local

    days = max(1, min(7, days))
    start = now_local(user.timezone).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    end = local_to_utc(start + timedelta(days=days), user.timezone)
    rows = (await s.execute(select(Reminder).where(
        Reminder.user_id == user.id, Reminder.status == "active", Reminder.next_fire_at.is_not(None),
        Reminder.next_fire_at < end).order_by(Reminder.next_fire_at).limit(30))).scalars().all()
    items = [{"title": r.title, "when": human_time(r.next_fire_at, user.timezone)} for r in rows]
    text = "；".join(f"{x['when']} {x['title']}" for x in items) or "这段时间没有安排"
    return {"text": text, "items": items, "page": "pages/board/index"}


class ListIn(BaseModel):
    list: str = Field(default="待办", max_length=20)
    # 上一行的字段名 list 遮住了内置的 list，这里要写 builtins.list（Python 3.13 及以前，类体里的注解是立即求值的）
    items: builtins.list[str] = Field(min_length=1, max_length=20)


@router.post("/list")
async def add_list(body: ListIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.list, *body.items, scene=2)
    await _exec(s, user, "add_list_items", {"list": body.list, "items": body.items})
    return {"text": f"记到「{body.list}」：{'、'.join(body.items)}", "page": "pages/records/index"}


class ExpenseIn(BaseModel):
    amount: float = Field(gt=0, le=1_000_000)
    category: str = Field(default="", max_length=10)
    note: str = Field(default="", max_length=100)


@router.post("/expense")
async def expense(body: ExpenseIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.category, body.note, scene=2)
    args = {"amount": body.amount, "note": body.note}
    if body.category:
        args["category"] = body.category
    result, _action = await _exec(s, user, "add_expense", args)
    budget = result.get("budget") or ""
    return {"text": f"记了一笔 {body.amount:g} 元" + (f"（{body.note}）" if body.note else "") + (f"，{budget}" if budget else ""),
            "page": "pages/money/index"}
