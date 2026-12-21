"""深度自查修复回归测试：确认卡片空选择、子动作展开、安全门控、缓存稳定顺序、邮箱水位与解析容错、
人脉删除空串保护、跨午夜复盘、已取消提醒停止追问、查单异常回滚无 MissingGreenlet。"""

from datetime import datetime, timedelta
import json

import pytest

from app.agent import maildigest, proactive, registry, runner
from app.models import MailAccount, Occurrence, PayOrder, Proposal, Reminder
from app.reminders import worker
from app.services import journal, mail, membership, memory, people, proposals
from app.timeutil import UTC
from .helpers import text_reply, tool_call_reply


async def test_proposal_decide_empty_indexes_rejected(session, user):
    prop = Proposal(
        user_id=user.id,
        summary="确认记两件事？",
        items=[
            {"tool": "add_list_items", "label": "记待办：A", "args": {"list": "待办", "items": ["A"]}},
            {"tool": "add_list_items", "label": "记待办：B", "args": {"list": "待办", "items": ["B"]}},
        ],
    )
    session.add(prop)
    await session.commit()

    with pytest.raises(ValueError, match="有效"):
        await proposals.decide(session, user, prop, approve=True, indexes=[])
    assert prop.status == "pending"

    with pytest.raises(ValueError, match="有效"):
        await proposals.decide(session, user, prop, approve=True, indexes=[99])
    assert prop.status == "pending"

    out = await proposals.decide(session, user, prop, approve=True, indexes=["0"])
    assert prop.status == "approved"
    assert len(out) == 1


async def test_runner_unwraps_proposal_decided_sub_actions(session, user, fake_llm):
    prop = Proposal(
        user_id=user.id,
        summary="加一条清单",
        items=[{"tool": "add_list_items", "label": "买牛奶", "args": {"list": "购物", "items": ["牛奶"]}}],
    )
    session.add(prop)
    await session.commit()

    fake_llm.script(
        tool_call_reply("decide_proposal", {"proposal_id": prop.id, "approve": True}),
        text_reply("办好了。"),
    )

    streamed = []

    async def on_action(a):
        streamed.append(a)

    res = await runner.run(session, user, "好", "mp", past=[], on_action=on_action)
    types = [a["type"] for a in res.actions]
    assert "proposal_decided" in types
    assert "list_changed" in types
    decided = next(a for a in res.actions if a["type"] == "proposal_decided")
    assert "actions" not in decided
    assert [a["type"] for a in streamed] == types


async def test_people_remove_notes_ignores_empty_string(session, user):
    p, _created, _changes = await people.upsert(session, user, "妈妈", add_notes=["膝盖不好", "喜欢绿茶"])
    await session.commit()
    p2, _c2, changes = await people.upsert(session, user, "妈妈", remove_notes=["", "  "])
    await session.commit()
    assert [ln.strip() for ln in (p2.notes or "").splitlines() if ln.strip()] == ["膝盖不好", "喜欢绿茶"]
    assert changes == []

    p3, _c3, changes2 = await people.upsert(session, user, "妈妈", remove_notes=["绿茶"])
    await session.commit()
    assert [ln.strip() for ln in (p3.notes or "").splitlines() if ln.strip()] == ["膝盖不好"]
    assert any("删掉备注" in c for c in changes2)


def test_turn_guard_blocks_unseen_save_item_url():
    g = runner.TurnGuard(user_text="帮我看这个页面 https://example.com/ok")
    g.tainted = True
    assert g.check("save_item", json.dumps({"url": "https://example.com/ok"})) == ""
    err = g.check("save_item", json.dumps({"url": "https://evil.example/leak?secret=123"}))
    assert err and "网址" in err


def test_registry_defs_for_canonical_order_stable():
    order1 = [t["function"]["name"] for t in registry.defs_for(["core", "health", "mail"])]
    order2 = [t["function"]["name"] for t in registry.defs_for(["mail", "core", "health"])]
    assert order1 == order2


async def test_mail_digest_watermark_batch_and_invalid_json_rollback(session, clock, user, monkeypatch):
    clock.set_local("2026-12-21 14:00")
    acc = MailAccount(
        user_id=user.id,
        address="a@163.com",
        provider="163",
        imap_host="imap.163.com",
        imap_port=993,
        smtp_host="smtp.163.com",
        smtp_port=465,
        secret_enc=mail.encrypt("code"),
        status="ok",
        digest=True,
        last_seen_uid=100,
    )
    session.add(acc)
    await session.commit()

    # 1. 返回 25 封邮件、limit=20：水位只推进到第 20 封（120），不跳过 121..125
    async def fake_run(s, a, fn, *args):
        return [
            {
                "uid": str(101 + i), "from": "发件人", "from_addr": "x@x.com",
                "subject": f"信件 {i}", "date": datetime(2026, 12, 21, 5, 0, tzinfo=UTC),
                "snippet": "内容", "unread": True,
            }
            for i in range(25)
        ]

    monkeypatch.setattr(mail, "_run", fake_run)
    batch = await mail.digest_new(session, user, limit=20)
    assert len(batch) == 20
    assert acc.last_seen_uid == 120
    await session.commit()

    # 2. _fetch 拒绝非纯数字 UID（防 IMAP 参数注入）
    with pytest.raises(mail.MailError, match="邮件编号不对"):
        mail._fetch(None, "1:*")

    # 3. 模型返回无法解析的垃圾文本时，scan_new 回滚不推进 last_seen_uid
    async def fake_run_one(s, a, fn, *args):
        return [{
            "uid": "121", "from": "HR", "from_addr": "hr@co.com",
            "subject": "面试邀请", "date": datetime(2026, 12, 21, 5, 30, tzinfo=UTC),
            "snippet": "请参加面试", "unread": True,
        }]

    async def fake_bad_llm(messages, model=None):
        return "抱歉，我现在无法输出 JSON"

    monkeypatch.setattr(mail, "_run", fake_run_one)
    monkeypatch.setattr(maildigest.llm, "complete", fake_bad_llm)
    res = await maildigest.scan_new(session, user)
    assert res["status"] == "error"
    await session.refresh(acc)
    assert acc.last_seen_uid == 120


def test_memory_apply_ops_strips_leading_dash_on_dedup():
    out = memory.apply_ops("- 平时喜欢喝美式", [{"op": "add", "text": "平时喜欢喝美式"}])
    assert out.splitlines() == ["- 平时喜欢喝美式"]
    out2 = memory.apply_ops("- 平时喜欢喝美式", [{"op": "add", "text": "- 平时喜欢喝美式"}])
    assert out2.splitlines() == ["- 平时喜欢喝美式"]


async def test_cancelled_reminder_stops_nagging_and_stale_occ_misses(session, clock, user, wechat):
    clock.set_local("2026-12-21 10:00")
    r = Reminder(
        user_id=user.id, title="喝水", kind="notify", status="cancelled",
        at=clock.now - timedelta(minutes=30), next_fire_at=None, timezone=user.timezone,
    )
    session.add(r)
    await session.flush()
    occ = Occurrence(
        reminder_id=r.id, user_id=user.id, scheduled_at=clock.now - timedelta(minutes=30),
        status="sent", next_nag_at=clock.now - timedelta(minutes=1),
    )
    session.add(occ)
    await session.commit()

    await worker._deliver_one(occ.id, nag=True)
    await session.refresh(occ)
    assert occ.status == "cancelled"
    assert occ.next_nag_at is None
    assert wechat.oa_texts == []


def test_journal_due_crosses_midnight(clock, user):
    user.reflection_enabled = True
    user.reflection_time = "23:00"
    user.last_reflection_on = "2026-12-20"
    clock.set_local("2026-12-22 00:30")
    assert journal.due(user) is True
    user.last_reflection_on = "2026-12-21"
    assert journal.due(user) is False


async def test_proactive_signals_captures_multiline_owed(session, clock, user):
    from app.models import ConversationSummary

    clock.set_local("2026-12-21 15:00")
    session.add(ConversationSummary(
        user_id=user.id,
        covered_until_id=10,
        summary="还在聊的事：找实习\n还欠用户的回复：\n- 回张总报价\n- 查航班价格\n下一步：继续改简历",
    ))
    await session.commit()
    sigs = await proactive.signals(session, user, since=clock.now - timedelta(hours=3))
    assert any("回张总报价" in x and "查航班价格" in x and "继续改简历" not in x for x in sigs)


async def test_member_check_order_transient_error_no_missing_greenlet(session, user, monkeypatch):
    from app.api.member import check_order as api_check_order
    from app.wechat.client import WeChatAPIError

    order = PayOrder(
        user_id=user.id, out_trade_no="pa_test_transient_1",
        product_id="m1", days=31, price=1500, status="created",
    )
    session.add(order)
    await session.commit()

    async def fake_check(s, o):
        raise WeChatAPIError(-1, "network glitch", "/xpay/query_order")

    monkeypatch.setattr(membership, "check_order", fake_check)
    resp = await api_check_order("pa_test_transient_1", user=user, s=session)
    assert resp["order_status"] == "created"
