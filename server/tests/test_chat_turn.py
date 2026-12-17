"""一轮对话走完整个 agent 循环：模型先要求 create_reminder，拿到工具结果后再回一句话。
只换掉模型的 HTTP 接口（返回事先写好的流式回复），存消息、跑工具、配表情都是真的。"""

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import Message, Reminder
from app.services import chat
from app.timeutil import local_to_utc

from .helpers import text_reply, tool_call_reply


@pytest.mark.parametrize("public_base_url, expect_sticker", [
    ("https://api.test", True),
    ("", False),  # 没配对外地址：不发表情
])
async def test_chat_turn_creates_reminder_and_stores_reply(session, clock, user, settings, monkeypatch, fake_llm,
                                                           public_base_url, expect_sticker):
    monkeypatch.setattr(settings, "public_base_url", public_base_url)
    tomorrow = (clock.now_local(user.timezone) + timedelta(days=1)).strftime("%Y-%m-%d")
    fake_llm.script(
        tool_call_reply("create_reminder", {"title": "喝水", "at": f"{tomorrow} 15:00", "require_confirm": False}),
        text_reply("好的，", "明天 15:00 叫你喝水。"),
    )

    result, asked, reply = await chat.handle(session, user, "明天下午三点提醒我喝水", "mp")

    # 提醒建好了
    r = (await session.execute(select(Reminder).where(Reminder.user_id == user.id))).scalar_one()
    assert (r.title, r.status, r.require_confirm) == ("喝水", "active", False)
    assert r.next_fire_at == local_to_utc(datetime.fromisoformat(f"{tomorrow} 15:00"), user.timezone)

    # 用户这句和助理的回复都存下了
    await session.commit()
    msgs = (await session.execute(select(Message).where(Message.user_id == user.id).order_by(Message.id))).scalars().all()
    assert [(m.role, m.channel) for m in msgs] == [("user", "mp"), ("assistant", "mp")]
    assert msgs[0].id == asked.id and msgs[1].id == reply.id
    assert msgs[1].text == "好的，明天 15:00 叫你喝水。"

    # 回复里带着工具结果（重新打开聊天时还原小条）和表情
    types = [a["type"] for a in msgs[1].actions]
    assert types[0] == "reminder_created"
    assert msgs[1].actions[0]["reminder"]["id"] == r.id
    stickers = [a for a in msgs[1].actions if a["type"] == "sticker"]
    if expect_sticker:
        assert len(stickers) == 1
        assert stickers[0]["key"] in {"noted", "onit", "okay"}
        assert stickers[0]["url"] == f"https://api.test/static/stickers/{stickers[0]['key']}.png"
    else:
        assert stickers == []

    # 第二次调模型时，带上了 create_reminder 的结果
    assert len(fake_llm.requests) == 2
    first, second = fake_llm.requests
    assert "create_reminder" in {t["function"]["name"] for t in first["tools"]}
    tool_msgs = [m for m in second["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 1 and json.loads(tool_msgs[0]["content"])["reminder_id"] == r.id
