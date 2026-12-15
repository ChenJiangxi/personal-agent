"""小程序和服务号共用的一轮对话：存用户消息 → 跑 agent → 存回复。"""

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from ..agent import runner
from ..agent.llm import LLMError
from ..config import get_settings
from .. import media
from ..models import Attachment, Message, User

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
    attachments: list[Attachment] | None = None,
    on_status: runner.OnStatus | None = None,
    on_reset: runner.OnReset | None = None,
) -> tuple[runner.AgentResult, Message, Message]:
    """返回 (agent 结果, 存下的用户消息, 存下的回复)。附件要已提取好文字（Attachment.text）。"""
    past = await runner.history(s, user.id, get_settings().history_limit)
    attachments = attachments or []
    asked = Message(user_id=user.id, role="user", text=text, channel=channel,
                    attachment_ids=[a.id for a in attachments] or None)
    s.add(asked)
    await s.commit()
    model_text = text
    if attachments:
        model_text = (text + "\n\n" if text else "") + media.describe_for_model(attachments)
    # 不花模型的两件事：事件约定关键词匹配、取出「你不在时」没发出去的消息
    from . import inbox, intents, membership, usage

    if await usage.over_limit(s, user):
        reply = Message(user_id=user.id, role="assistant", channel=channel,
                        text="今天我们聊得有点多了，我先歇一下，明天继续。设好的提醒照常会准时叫你。")
        s.add(reply)
        await s.commit()
        return runner.AgentResult(text=reply.text), asked, reply

    if not await membership.take_message(s, user):
        # 今天的条数用完了：不调模型。小程序里带一张「开通会员」卡片（会员只是到了上限，不带）
        act = None if membership.is_member(user) else {"type": "member_limit", **(await membership.status_out(s, user))}
        reply = Message(user_id=user.id, role="assistant", channel=channel, text=membership.limit_text(user),
                        actions=[act] if act else None)
        s.add(reply)
        await s.commit()
        if act and on_action:
            await on_action(act)
        return runner.AgentResult(text=reply.text, actions=[act] if act else []), asked, reply
    await s.commit()

    from ..agent import crisis

    in_crisis = crisis.detect(text)  # 说到轻生、自伤：这一轮换一套回应方式（agent/crisis.py）
    fired = await intents.match(s, user, text)
    inbox_text = await inbox.take(s, user)
    await s.commit()
    from .. import tracing
    from . import memory

    # 这一轮记下的记忆，来源就是用户这句话（带图的算「图片」）
    src_token = memory.current_source.set({"source": "photo" if any(a.kind == "image" for a in attachments) else "chat",
                                           "msg_id": asked.id, "text": (text or "").strip()[:120]})
    try:
        return await _run_turn(s, user, text, channel, model_text, past, asked, attachments, fired, inbox_text,
                               on_delta, on_action, on_status, in_crisis, on_reset)
    finally:
        memory.current_source.reset(src_token)


async def _run_turn(s, user, text, channel, model_text, past, asked, attachments, fired, inbox_text,
                    on_delta, on_action, on_status, in_crisis=False, on_reset=None):
    from .. import tracing

    async with tracing.trace("chat", user.id, (text or "（发来附件）")[:60]) as tr:
        try:
            # 来自图片或文件的事，改数据前必须先出确认卡片。整轮限时，超时按出错处理
            async with asyncio.timeout(get_settings().turn_timeout):
                result = await runner.run(
                    s, user, model_text, channel, past=past, on_delta=on_delta, on_action=on_action,
                    on_status=on_status, gate_writes=bool(attachments), fired_intents=fired, inbox_text=inbox_text,
                    crisis=in_crisis, on_reset=on_reset,
                )
        except LLMError as e:
            log.error("模型调用失败：%s", e)
            tr.status, tr.error = "error", f"LLMError: {str(e)[:250]}"
            result = runner.AgentResult(text=FAIL_TEXT)
            failed = True
        except Exception as e:  # noqa: BLE001
            log.exception("agent 出错")
            tr.status, tr.error = "error", f"{e.__class__.__name__}: {str(e)[:250]}"
            await s.rollback()
            await s.refresh(user)
            result = runner.AgentResult(text=FAIL_TEXT)
            failed = True
        else:
            failed = False
    if failed:  # 没回成的这条不算进今天的条数
        from . import membership

        try:
            await membership.give_back_message(s, user)
        except Exception:  # noqa: BLE001
            log.warning("退回条数失败 user=%s", user.id)
    # 回复里不留内部标记（历史里的系统附注、日期标签，模型偶尔会照着写）；流式已经发出去的，小程序收到 done 时换成这一版
    result.text = runner.clean_reply(result.text)
    if in_crisis and not failed:
        from ..agent import crisis

        result.text = crisis.guard_reply(result.text)
    if channel in ("mp", "oa") and not in_crisis:
        from . import stickers

        key = stickers.for_turn(user, text, result.actions, failed=failed)
        if key and stickers.take(user.id, key, force=stickers.is_requested(text)):
            act = stickers.action(key)
            result.actions.append(act)
            if on_action:
                try:
                    await on_action(act)
                except Exception:  # noqa: BLE001  推给小程序失败不影响存回复，刷新后能看到
                    log.info("表情没推到小程序 user=%s", user.id)
    reply = Message(user_id=user.id, role="assistant", text=result.text or "嗯。", channel=channel,
                    actions=result.actions or None, tool_log=result.tool_log or None)
    s.add(reply)
    await s.commit()
    return result, asked, reply


async def replace_reply(s: AsyncSession, reply: Message, text: str) -> None:
    """内容安全检查不通过时，把存下的回复换掉。"""
    reply.text = text
    await s.commit()
