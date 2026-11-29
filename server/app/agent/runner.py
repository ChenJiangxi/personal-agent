"""一轮对话：系统提示 + 最近聊天记录 + 用户这句话 → 模型 → （工具 → 模型）… → 回复。"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Attachment, ConversationSummary, Message, Task, User
from . import llm, prompts, tools

log = logging.getLogger(__name__)

MAX_STEPS = 6

OnDelta = Callable[[str], Awaitable[None]]
OnAction = Callable[[dict], Awaitable[None]]
OnStatus = Callable[[str], Awaitable[None]]

# 调用工具时显示在聊天顶部的状态
TOOL_STATUS = {
    "get_weather": "正在查天气…",
    "read_webpage": "正在读网页…",
    "propose_actions": "正在整理要你确认的事…",
    "decide_proposal": "正在办…",
    "create_reminder": "正在设提醒…",
    "update_reminder": "正在改提醒…",
    "add_expense": "正在记账…",
    "expense_summary": "正在算账…",
    "add_list_items": "正在记到清单…",
    "create_watch": "正在安排盯着…",
    "create_invite": "正在准备卡片…",
    "schedule_followup": "记下了，到时来问你…",
    "create_goal": "正在拆步骤…",
    "update_goal": "正在记进展…",
    "save_document": "正在写…",
    "update_document": "正在改…",
    "read_document": "正在翻文档…",
    "save_item": "正在存…",
    "search_saved": "正在翻收藏…",
    "read_saved": "正在翻收藏…",
    "person_save": "记下了…",
    "person_find": "正在想想 TA…",
    "email_search": "正在翻邮箱…",
    "email_read": "正在看邮件…",
    "email_send": "正在发邮件…",
    "create_image": "正在画…",
    "space_create": "正在搭页面…",
    "space_update": "正在改页面…",
    "budget_set": "记下了…",
    "bill_save": "记下了…",
    "money_overview": "正在算账…",
    "share_list": "正在共享…",
}


def _status_for(name: str, raw_args: str) -> str:
    if name == "web_search":
        try:
            q = json.loads(raw_args or "{}").get("query", "")
        except ValueError:
            q = ""
        return f"正在搜索：{q[:16]}…" if q else "正在搜索…"
    if name.startswith("mcp_"):
        from . import mcp_tools

        return f"正在用外部服务 {mcp_tools.server_of(name) or ''}…"
    return TOOL_STATUS.get(name, "正在处理…")


@dataclass
class AgentResult:
    text: str
    actions: list[dict] = field(default_factory=list)


SESSION_GAP = timedelta(hours=6)  # 隔这么久没说话算新的一段
HISTORY_BUDGET = 6000  # 带进提示的近期原文，按字数算
MSG_CAP = 600  # 单条消息最多带多少字
PUSH_CAP = 200


async def history(s: AsyncSession, user_id: int, limit: int) -> list[dict]:
    """近期原文：只取当前这一段对话（6 小时内连续的），且在摘要已覆盖的位置之后，按字数预算从新往旧取。"""
    summary = await s.get(ConversationSummary, user_id)
    covered = summary.covered_until_id if summary else 0
    rows = (
        await s.execute(
            select(Message).where(Message.user_id == user_id, Message.id > covered)
            .order_by(Message.id.desc()).limit(max(limit, 40))
        )
    ).scalars().all()
    picked, used, prev_time = [], 0, None
    for m in rows:
        if prev_time is not None and prev_time - m.created_at > SESSION_GAP:
            break  # 更早的属于上一段，靠摘要
        cap = PUSH_CAP if m.channel == "push" else MSG_CAP
        size = min(len(m.text), cap)
        if used + size > HISTORY_BUDGET and picked:
            break
        picked.append(m)
        used += size
        prev_time = m.created_at
    rows = list(reversed(picked))
    att_ids = {i for m in rows for i in (m.attachment_ids or [])}
    atts = {}
    if att_ids:
        atts = {a.id: a for a in (await s.execute(select(Attachment).where(Attachment.id.in_(att_ids)))).scalars()}
    out = []
    for m in rows:
        cap = PUSH_CAP if m.channel == "push" else MSG_CAP
        text = m.text if len(m.text) <= cap else m.text[:cap] + "…（已截短）"
        if m.channel == "push":
            text = f"（主动发出）{text}"
        for i in m.attachment_ids or []:
            a = atts.get(i)
            if a:
                # 历史里只留一段摘要，完整内容只在用户刚发来的那一轮给
                text += f"\n[附{'图' if a.kind == 'image' else '件'}「{a.name}」：{(a.text or '')[:300]}]"
        out.append({"role": "assistant" if m.role == "assistant" else "user", "content": text})
    return out


async def _loop(s, user, messages, toolset, on_delta, on_action, on_status=None, gate_writes=False,
                max_steps: int = MAX_STEPS, model: str | None = None, on_tool=None) -> AgentResult:
    """on_tool(name, raw_args, result)：每次工具调用完成后调用（后台任务用来记办事过程）。"""
    texts: list[str] = []
    actions: list[dict] = []
    from ..services import usage as usage_svc

    for _step in range(max_steps):
        content, calls, used = "", [], {}
        async for ev in llm.stream(messages, toolset, model=model):
            if ev["type"] == "delta":
                if on_delta:
                    await on_delta(ev["text"])
            else:
                content, calls, used = ev["content"], ev["tool_calls"], ev.get("usage") or {}
        await usage_svc.add(s, user, 1, used)
        await s.commit()
        if content.strip():
            texts.append(content.strip())
        if not calls:
            break
        messages.append(
            {
                "role": "assistant",
                "content": content or "",
                "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                    for c in calls
                ],
            }
        )
        allowed = {t["function"]["name"] for t in toolset}
        for c in calls:
            if on_status:
                await on_status(_status_for(c["name"], c["arguments"]))
            if c["name"] in allowed:
                result, action = await tools.execute(s, user, c["name"], c["arguments"], gate_writes=gate_writes)
            else:
                result, action = {"ok": False, "error": "这里不能用这个工具"}, None
            log.info("工具 %s → %s", c["name"], str(result)[:300])
            if on_tool:
                await on_tool(c["name"], c["arguments"], result)
            if action:
                actions.append(action)
                if on_action:
                    await on_action(action)
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(result, ensure_ascii=False)})
        # 工具之后模型往往还会接着说话；中间穿插一个换行，前端拼接时不粘连
        if on_delta and texts:
            await on_delta("\n")
    else:
        texts.append("（这件事步骤有点多，我先停在这里，你再说一下要我做什么？）")
    return AgentResult(text="\n".join(texts).strip(), actions=actions)


async def run(
    s: AsyncSession,
    user: User,
    user_text: str,
    channel: str,
    *,
    past: list[dict],
    on_delta: OnDelta | None = None,
    on_action: OnAction | None = None,
    on_status: OnStatus | None = None,
    gate_writes: bool = False,
    fired_intents: list | None = None,
    inbox_text: str = "",
) -> AgentResult:
    system = await prompts.system_prompt(s, user, channel, query=user_text[:500], fired_intents=fired_intents,
                                         inbox_text=inbox_text)
    messages = [{"role": "system", "content": system}]
    messages += past
    messages.append({"role": "user", "content": user_text})
    return await _loop(s, user, messages, tools.all_tools(), on_delta, on_action, on_status, gate_writes)


async def generate_push(s: AsyncSession, user: User, task_prompt: str) -> str:
    """定时生成内容（每日简报、下周预览、主动跟进）：只给只读工具，可以查天气、搜索、看清单。"""
    st = get_settings()
    messages = [
        {"role": "system", "content": await prompts.system_prompt(s, user, "push", query=task_prompt[:300])},
        *await history(s, user.id, min(10, st.history_limit)),
        {"role": "user", "content": f"（定时任务，不是用户此刻说的话）{task_prompt}"},
    ]
    result = await _loop(s, user, messages, tools.readonly_tools(), None, None)
    return result.text


TASK_PROMPT = (
    "（后台任务，用户不在线，做完会把结果推给他）\n任务：{goal}\n"
    "可以多步搜索、读网页、查天气、看记忆和技能。最后只输出给用户的结果：结构清楚（小标题或编号），"
    "说明信息来源，800 字以内；做不到的部分直说。"
)


def _step_of(name: str, raw_args: str, result: dict) -> tuple[dict, list[dict]]:
    """一次工具调用 → 办事过程里的一步，和查到的来源。"""
    from urllib.parse import urlparse

    try:
        args = json.loads(raw_args or "{}")
    except ValueError:
        args = {}
    if not isinstance(args, dict):
        args = {}
    sources = []
    if name == "web_search":
        step = {"kind": "search", "label": f"搜索：{(args.get('query') or '')[:30]}",
                "detail": f"找到 {len((result or {}).get('results') or [])} 条"}
        for r in ((result or {}).get("results") or [])[:4]:
            sources.append({"title": (r.get("title") or "")[:80], "url": r.get("url", ""),
                            "site": (urlparse(r.get("url", "")).hostname or "").removeprefix("www.")})
    elif name == "read_webpage":
        title = (result or {}).get("title") or args.get("url", "")
        step = {"kind": "read", "label": f"读网页：{title[:30]}", "detail": (result or {}).get("site", "")}
        if (result or {}).get("ok"):
            sources.append({"title": title[:80], "url": result.get("url", ""), "site": result.get("site", "")})
    elif name in ("memory_search", "conversation_search", "search_saved", "read_saved", "person_find", "goals_overview",
                  "find_documents", "read_document", "skill_view", "space_read", "money_overview", "show_lists"):
        step = {"kind": "think", "label": _status_for(name, raw_args).rstrip("…"), "detail": ""}
    else:
        step = {"kind": "tool", "label": _status_for(name, raw_args).rstrip("…"), "detail": ""}
    if isinstance(result, dict) and result.get("ok") is False:
        step["detail"] = (result.get("error") or "没成功")[:60]
    return step, sources


async def run_task(s: AsyncSession, user: User, task: Task) -> str:
    """后台任务：步数上限更高、只读工具；每一步写进 task.steps 和 task.progress，查到的来源写进 task.sources，
    小程序「办事过程」页实时显示。"""
    from ..timeutil import iso_local, utcnow

    log_steps: list[dict] = list(task.steps or [])
    sources: list[dict] = list(task.sources or [])

    async def add_step(step: dict):
        await s.refresh(task, ["status"])
        if task.status == "cancelled":
            return  # 用户取消了：不再追加步骤，也不覆盖「已取消」
        step = {"at": iso_local(utcnow(), user.timezone), **step}
        log_steps.append(step)
        task.steps = log_steps[-40:]  # 整份重新赋值，JSON 列才会落库
        task.progress = f"第 {len(log_steps)} 步：{step['label']}"[:200]
        await s.commit()

    async def on_tool(name, raw_args, result):
        step, found = _step_of(name, raw_args, result)
        for src in found:
            if src["url"] and all(x["url"] != src["url"] for x in sources):
                sources.append(src)
        task.sources = sources[:12]
        await add_step(step)

    await add_step({"kind": "think", "label": "看了一下要办的事，开始查", "detail": ""})

    messages = [
        {"role": "system", "content": await prompts.system_prompt(s, user, "push", query=task.goal[:300])},
        {"role": "user", "content": TASK_PROMPT.format(goal=task.goal)},
    ]
    result = await _loop(s, user, messages, tools.readonly_tools(), None, None, max_steps=14, on_tool=on_tool)
    await add_step({"kind": "write", "label": "整理成结果", "detail": f"{len(result.text)} 字"})
    return result.text


WATCH_PROMPT = (
    "（定时任务：帮用户盯着「{title}」）\n要做的检查：{check}\n上次查到的情况：{last}\n"
    "现在用工具查一下。然后只输出一段，按下面格式之一开头：\n"
    "NOTIFY: 给用户的通知（有值得告诉用户的变化或满足了条件时；60 字以内，说清变化和来源）\n"
    "SAME: 当前情况的一句话摘要（没有值得打扰用户的变化；这句不会发给用户）"
)


async def check_watch(s: AsyncSession, user: User, title: str, check: str, last: str) -> tuple[bool, str]:
    """返回 (要不要通知, 文字)。模型没按格式回答时按「没变化」处理，宁可少打扰。"""
    text = await generate_push(s, user, WATCH_PROMPT.format(title=title, check=check, last=last or "还没查过"))
    text = text.strip()
    if text.upper().startswith("NOTIFY"):
        return True, text[len("NOTIFY"):].lstrip(" :：").strip()
    if text.upper().startswith("SAME"):
        return False, text[len("SAME"):].lstrip(" :：").strip()
    return False, text[:200]
