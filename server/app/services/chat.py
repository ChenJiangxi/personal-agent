"""小程序和服务号共用的一轮对话：存用户消息 → 跑 agent → 存回复。"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from ..agent import runner
from ..agent.llm import LLMError
from ..config import get_settings
from ..models import Message, User

log = logging.getLogger(__name__)

FAIL_TEXT = "我这边出了点问题，没处理成。过一会儿再发我一次？"


async def handle(
    s: AsyncSession,
    user: User,
    text: str,
    channel: str,
    *,
    on_delta: runner.OnDelta | None = None,
    on_action: runner.OnAction | None = None,
) -> tuple[runner.AgentResult, Message, Message]:
    """返回 (agent 结果, 存下的用户消息, 存下的回复)。"""
    past = await runner.history(s, user.id, get_settings().history_limit)
    asked = Message(user_id=user.id, role="user", text=text, channel=channel)
    s.add(asked)
    await s.commit()
    try:
        result = await runner.run(s, user, text, channel, past=past, on_delta=on_delta, on_action=on_action)
    except LLMError as e:
        log.error("模型调用失败：%s", e)
        result = runner.AgentResult(text=FAIL_TEXT)
    except Exception:  # noqa: BLE001
        log.exception("agent 出错")
        await s.rollback()
        await s.refresh(user)
        result = runner.AgentResult(text=FAIL_TEXT)
    reply = Message(user_id=user.id, role="assistant", text=result.text or "嗯。", channel=channel)
    s.add(reply)
    await s.commit()
    return result, asked, reply


async def replace_reply(s: AsyncSession, reply: Message, text: str) -> None:
    """内容安全检查不通过时，把存下的回复换掉。"""
    reply.text = text
    await s.commit()
