"""一轮对话：系统提示 + 最近聊天记录 + 用户这句话 → 模型 → （工具 → 模型）… → 回复。"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Message, User
from . import llm, prompts, tools

log = logging.getLogger(__name__)

MAX_STEPS = 5

OnDelta = Callable[[str], Awaitable[None]]
OnAction = Callable[[dict], Awaitable[None]]


@dataclass
class AgentResult:
    text: str
    actions: list[dict] = field(default_factory=list)


async def history(s: AsyncSession, user_id: int, limit: int) -> list[dict]:
    rows = (
        await s.execute(
            select(Message).where(Message.user_id == user_id).order_by(Message.id.desc()).limit(limit)
        )
    ).scalars().all()
    out = []
    for m in reversed(rows):
        text = m.text
        if m.channel == "push":
            text = f"（主动发出）{text}"
        out.append({"role": "assistant" if m.role == "assistant" else "user", "content": text})
    return out


async def run(
    s: AsyncSession,
    user: User,
    user_text: str,
    channel: str,
    *,
    past: list[dict],
    on_delta: OnDelta | None = None,
    on_action: OnAction | None = None,
) -> AgentResult:
    messages = [{"role": "system", "content": await prompts.system_prompt(s, user, channel)}]
    messages += past
    messages.append({"role": "user", "content": user_text})

    texts: list[str] = []
    actions: list[dict] = []
    for _step in range(MAX_STEPS):
        content, calls = "", []
        async for ev in llm.stream(messages, tools.TOOLS):
            if ev["type"] == "delta":
                if on_delta:
                    await on_delta(ev["text"])
            else:
                content, calls = ev["content"], ev["tool_calls"]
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
        for c in calls:
            result, action = await tools.execute(s, user, c["name"], c["arguments"])
            log.info("工具 %s → %s", c["name"], result)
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


async def generate_push(s: AsyncSession, user: User, task_prompt: str) -> str:
    """kind=agent 的提醒到点时生成内容：不带工具，只看记忆和已设提醒。"""
    st = get_settings()
    messages = [
        {"role": "system", "content": await prompts.system_prompt(s, user, "push")},
        *await history(s, user.id, min(10, st.history_limit)),
        {"role": "user", "content": f"（定时任务，不是用户此刻说的话）{task_prompt}"},
    ]
    return await llm.complete(messages)
