"""定时邮箱播报测试：早间首次汇总 + 白天每 3 小时增量检查 + 免打扰静音 + 已读不漏 + 纯验证码零模型调用。"""

from datetime import datetime, timedelta

from app import jobs
from app.agent import maildigest
from app.models import MailAccount
from app.services import mail
from app.timeutil import UTC


async def _add_mail_account(session, user, *, last_seen_uid=100, last_digest_on=None, last_checked_at=None, digest=True):
    acc = MailAccount(
        user_id=user.id,
        address="test@163.com",
        provider="163",
        imap_host="imap.163.com",
        imap_port=993,
        smtp_host="smtp.163.com",
        smtp_port=465,
        secret_enc=mail.encrypt("dummycode"),
        status="ok",
        digest=digest,
        digest_time="08:30",
        last_digest_on=last_digest_on,
        last_seen_uid=last_seen_uid,
        last_checked_at=last_checked_at,
    )
    session.add(acc)
    await session.commit()
    return acc


async def test_mail_digests_schedule_morning_3h_and_quiet_hours(session, clock, user, monkeypatch):
    user.member_until = datetime(2027, 1, 1)
    user.quiet_start = "23:00"
    user.quiet_end = "08:00"
    acc = await _add_mail_account(session, user, last_digest_on="2026-12-17")

    calls: list[tuple[int, bool]] = []

    async def fake_run(s, u, *, is_morning=False):
        calls.append((u.id, is_morning))
        return "empty"

    dispatched: list[int] = []

    def fake_dispatch(uids, fn, kind):
        dispatched.extend(uids)

    monkeypatch.setattr(maildigest, "run", fake_run)
    monkeypatch.setattr(jobs, "_dispatch", fake_dispatch)

    # 07:50 处于免打扰且未到 08:30：不跑
    clock.set_local("2026-12-18 07:50")
    await jobs.mail_digests()
    assert dispatched == []

    # 08:35 达到 digest_time 且今日未跑过：应触发早间首次整理
    clock.set_local("2026-12-18 08:35")
    await jobs.mail_digests()
    assert dispatched == [user.id]

    # 模拟早间整理完成后：08:50 未满 30 分钟，不跑
    dispatched.clear()
    acc.last_digest_on = "2026-12-18"
    acc.last_checked_at = clock.now
    await session.commit()

    clock.set_local("2026-12-18 08:50")
    await jobs.mail_digests()
    assert dispatched == []

    # 09:10 距 08:35 已超 30 分钟：触发白天检查
    clock.set_local("2026-12-18 09:10")
    await jobs.mail_digests()
    assert dispatched == [user.id]

    # 23:10 进入免打扰（即使距离上次检查已超 30 分钟）：不打扰
    dispatched.clear()
    clock.set_local("2026-12-18 23:10")
    await jobs.mail_digests()
    assert dispatched == []


async def test_digest_new_fetches_all_read_and_unread_since_uid(session, user, monkeypatch):
    acc = await _add_mail_account(session, user, last_seen_uid=500)
    seen_calls = []

    async def fake_run(s, a, fn, *args):
        seen_calls.append((fn.__name__, args))
        return [
            {
                "uid": "501", "from": "聚宽投资", "from_addr": "hr@joinquant.com",
                "subject": "投递成功通知", "date": datetime(2026, 12, 18, 4, 48, tzinfo=UTC),
                "snippet": "5 个工作日内初筛", "unread": False,
            },
            {
                "uid": "502", "from": "OPC 大赛", "from_addr": "no-reply@opc.cn",
                "subject": "报名提交成功", "date": datetime(2026, 12, 18, 7, 1, tzinfo=UTC),
                "snippet": "编号 OPC-2026-SW-00183", "unread": True,
            },
        ]

    monkeypatch.setattr(mail, "_run", fake_run)
    items = await mail.digest_new(session, user, limit=20)
    assert len(items) == 2
    assert seen_calls[0][0] == "_new_since_sync"
    assert seen_calls[0][1][0] == 500
    assert acc.last_seen_uid == 502


async def test_maildigest_skips_otp_zero_llm_and_sends_important_daytime_batch(session, clock, user, monkeypatch):
    clock.set_local("2026-12-18 15:10")
    acc = await _add_mail_account(session, user, last_seen_uid=500, last_digest_on="2026-12-18")

    # 1. 仅收到一次性验证码时，本地跳过，0 次模型调用
    llm_calls = []

    async def fake_complete(messages, model=None):
        llm_calls.append(messages)
        return '[{"n": 1, "why": "投递成功，5工作日初筛"}, {"n": 2, "why": "OPC报名成功"}]'

    async def fake_digest_otp(s, u, limit=20):
        return [{"uid": "501", "from": "OPC", "subject": "邮箱验证码", "date": "2026-12-18T14:00", "snippet": "123456"}]

    monkeypatch.setattr(maildigest.llm, "complete", fake_complete)
    monkeypatch.setattr(mail, "digest_new", fake_digest_otp)

    out1 = await maildigest.run(session, user, is_morning=False)
    assert out1 == "empty"
    assert len(llm_calls) == 0
    await session.refresh(acc)
    assert acc.last_checked_at is not None

    # 2. 收到投递回执 + 报名确认 + 安全提醒：正常调模型并按白天标题发送
    sent_payloads = []

    async def fake_digest_real(s, u, limit=20):
        return [
            {"uid": "502", "from": "聚宽投资", "subject": "投递成功通知", "date": "2026-12-18T12:48", "snippet": "5个工作日内初筛"},
            {"uid": "503", "from": "OPC 大赛", "subject": "报名提交成功", "date": "2026-12-18T15:01", "snippet": "编号 OPC-2026-SW-00183"},
        ]

    async def fake_send_free(s, u, oa_text, page, mp_values, **kwargs):
        sent_payloads.append((oa_text, mp_values, kwargs))
        return "oa"

    monkeypatch.setattr(mail, "digest_new", fake_digest_real)
    monkeypatch.setattr(maildigest.delivery, "send_free", fake_send_free)

    out2 = await maildigest.run(session, user, is_morning=False)
    assert out2 == "sent:oa"
    assert len(llm_calls) == 1
    assert "刚收到 2 封要关注的邮件：" in sent_payloads[0][0]
    assert sent_payloads[0][1]["title"] == "新收到重要邮件"
    assert not maildigest._is_obvious_noise({"subject": "网易邮箱安全：新设备登录提醒（验证码未通过）"})


async def test_maildigest_extracts_sanitized_proposal_and_executes_all_tools(session, clock, user, monkeypatch):
    import json
    from sqlalchemy import select
    from app.models import Bill, Expense, ListItem, Proposal, Reminder
    from app.services import proposals

    clock.set_local("2026-12-18 15:10")
    await _add_mail_account(session, user, last_seen_uid=600, last_digest_on="2026-12-18")

    llm_reply = json.dumps({
        "emails": [
            {"n": 1, "why": "中行信用卡账单 1280元，12月25日还款"},
            {"n": 2, "why": "聚宽一面 12月20日 14:00"},
        ],
        "actions": [
            # 合法的 4 种白名单动作
            {"tool": "create_reminder", "label": "设提醒：12月20日 13:30 聚宽一面",
             "args": {"title": "聚宽一面", "at": "2026-12-20 13:30"}},
            {"tool": "add_list_items", "label": "记待办：准备聚宽一面（12月20日）",
             "args": {"list": "今天", "items": ["准备聚宽一面"], "due": "2026-12-20"}},
            {"tool": "add_expense", "label": "记一笔：报名费 99 元",
             "args": {"amount": 99, "category": "学习", "note": "大赛报名费"}},
            {"tool": "bill_save", "label": "记账单：中行信用卡 12月25日 1280元",
             "args": {"name": "中行信用卡", "amount": 1280, "cycle": "monthly", "next_due": "2026-12-25", "remind_days_before": 2}},
            # 非法动作：应被严格过滤
            {"tool": "create_reminder", "label": "过期提醒",
             "args": {"title": "过去的", "at": "2026-12-18 10:00"}},
            {"tool": "create_reminder", "label": "相对词标题提醒",
             "args": {"title": "今晚截止报名", "at": "2026-12-20 10:00"}},
            {"tool": "mail_send", "label": "非法发信",
             "args": {"to": "a@b.com", "subject": "hi"}},
        ],
    }, ensure_ascii=False)

    async def fake_complete(messages, model=None):
        return llm_reply

    async def fake_digest(s, u, limit=20):
        return [
            {"uid": "601", "from": "中国银行", "subject": "信用卡电子账单", "date": "2026-12-18T14:30", "snippet": "应还1280元，12月25日到期"},
            {"uid": "602", "from": "聚宽投资", "subject": "面试邀请", "date": "2026-12-18T14:50", "snippet": "12月20日14:00线上初面"},
        ]

    sent = []

    async def fake_send_free(s, u, oa_text, page, mp_values, **kwargs):
        sent.append((oa_text, kwargs))
        return "oa"

    monkeypatch.setattr(maildigest.llm, "complete", fake_complete)
    monkeypatch.setattr(mail, "digest_new", fake_digest)
    monkeypatch.setattr(maildigest.delivery, "send_free", fake_send_free)

    out = await maildigest.run(session, user, is_morning=False)
    assert out == "sent:oa"
    oa_text, kwargs = sent[0]
    assert "回「好」我直接办好" in oa_text
    assert "过期提醒" not in oa_text
    assert "非法发信" not in oa_text

    action_types = [a["type"] for a in kwargs["actions"]]
    assert action_types == ["email_digest", "proposal_created"]

    prop = (await session.execute(select(Proposal).where(Proposal.user_id == user.id))).scalar_one()
    assert len(prop.items) == 4
    # 时间词列表名「今天」被规范为「待办」
    assert prop.items[1]["args"]["list"] == "待办"

    # 模拟用户一键确认，全部 4 类工具必须真实落库成功
    await proposals.decide(session, user, prop, approve=True)
    assert prop.status == "approved"
    assert len(prop.results) == 4
    assert all(r["ok"] for r in prop.results), prop.results

    assert (await session.execute(select(Reminder).where(Reminder.user_id == user.id, Reminder.title == "聚宽一面"))).scalar_one_or_none() is not None
    assert (await session.execute(select(ListItem).where(ListItem.user_id == user.id, ListItem.content == "准备聚宽一面"))).scalar_one_or_none() is not None
    assert (await session.execute(select(Expense).where(Expense.user_id == user.id, Expense.note == "大赛报名费"))).scalar_one_or_none() is not None
    assert (await session.execute(select(Bill).where(Bill.user_id == user.id, Bill.name == "中行信用卡"))).scalar_one_or_none() is not None


async def test_oa_reservation_horizon_18h_and_credits_cap_50(session, clock, user, monkeypatch):
    from app.api.memories import MAX_SUBSCRIPTION_CREDITS, SubscriptionIn, report_subscription
    from app.config import get_settings
    from app.models import Reminder
    from app.reminders import delivery
    from app.services import users

    clock.set_local("2026-12-18 15:00")
    now = clock.now
    user.oa_openid = "oa_test_open"
    user.oa_subscribed = True
    user.oa_window_opened_at = now - timedelta(hours=1)
    user.oa_window_sent = 2  # window_left = 3

    # 1 条在 6 小时内，3 条在 24–40 小时外：18h 预留窗内只计 1 条 → 3 - 1 >= 1 → 允许非到点推送
    for hrs in (6, 24, 30, 40):
        session.add(Reminder(
            user_id=user.id, title=f"r+{hrs}h", kind="notify", status="active",
            at=now + timedelta(hours=hrs), next_fire_at=now + timedelta(hours=hrs), timezone=user.timezone,
        ))
    await session.commit()
    assert await delivery.oa_allowed(session, user, "other") is True

    # 再加 2 条 18 小时内的提醒（共 3 条在 18h 内）→ 3 - 1 < 3 → 保留给到点提醒
    for hrs in (10, 14):
        session.add(Reminder(
            user_id=user.id, title=f"r+{hrs}h", kind="notify", status="active",
            at=now + timedelta(hours=hrs), next_fire_at=now + timedelta(hours=hrs), timezone=user.timezone,
        ))
    await session.commit()
    assert await delivery.oa_allowed(session, user, "other") is False

    # 订阅额度封顶 50
    tmpl = "tmpl_test_cap"
    monkeypatch.setattr(get_settings(), "mp_reminder_template_id", tmpl)
    row = await users.credit_row(session, user.id, tmpl)
    row.credits = MAX_SUBSCRIPTION_CREDITS - 1
    await session.commit()
    r1 = await report_subscription(SubscriptionIn(template_id=tmpl, accepted=True), user=user, s=session)
    assert r1["credits"] == MAX_SUBSCRIPTION_CREDITS
    r2 = await report_subscription(SubscriptionIn(template_id=tmpl, accepted=True), user=user, s=session)
    assert r2["credits"] == MAX_SUBSCRIPTION_CREDITS


def test_tutorial_discovery_command_aliases(user):
    from app.services import tutorial

    for alias in ("玩法", "玩法指南", "怎么用", "能做什么", "帮助", "help", "HELP", "?"):
        reply = tutorial.command(user, alias)
        assert reply is not None, alias
        assert "邮箱自动播报" in reply
        assert "Word" in reply
    assert tutorial.command(user, "今天吃什么") is None


async def test_morning_briefing_checks_mail_and_greets_with_user_title(session, clock, user, wechat, monkeypatch):
    import json
    from sqlalchemy import select
    from app.models import Message
    from app.services import briefing, ideas

    clock.set_local("2026-12-21 08:05")
    user.user_title = "老大"
    user.member_until = datetime(2027, 1, 1)
    user.oa_openid = "oa-open-brief"
    user.oa_subscribed = True
    user.oa_window_opened_at = clock.now - timedelta(hours=1)
    user.oa_window_sent = 0
    user.briefing_enabled = True
    user.briefing_time = "07:30"
    user.quiet_start = "23:00"
    user.quiet_end = "08:00"
    session.add(Message(user_id=user.id, role="user", text="你好", channel="oa"))
    acc = await _add_mail_account(session, user, last_seen_uid=700, last_digest_on="2026-12-20")

    # 早报推送窗内，proactive_checks 和 mail_digests 均礼让早报
    pro_uids, mail_uids = [], []
    monkeypatch.setattr(jobs, "_dispatch", lambda uids, fn, kind: (pro_uids if kind == "proactive" else mail_uids).extend(uids))
    await jobs.proactive_checks()
    await jobs.mail_digests()
    assert pro_uids == []
    assert mail_uids == []

    # 1. 有重要邮件：早报顺手查出并合进同一条晨间打招呼消息，不拆两条
    async def fake_digest(s, u, limit=20):
        return [{"uid": "701", "from": "阿里云", "subject": "阿里云备案订单处理通知",
                 "date": "2026-12-21T07:30", "snippet": "请于12月22日18:00前补充材料"}]

    async def fake_complete(messages, model=None):
        prompt = messages[0]["content"]
        if "新收到的邮件" in prompt:
            return json.dumps({
                "emails": [{"n": 1, "why": "备案订单需补充材料"}],
                "actions": [{"tool": "create_reminder", "label": "设提醒：12月22日 10:00 补充备案材料",
                             "args": {"title": "补充阿里云备案材料", "at": "2026-12-22 10:00"}}],
            }, ensure_ascii=False)
        return "阿里云发来备案订单处理通知，记得看一眼。"

    async def fake_ideas(s, u):
        return []

    monkeypatch.setattr(mail, "digest_new", fake_digest)
    monkeypatch.setattr(maildigest.llm, "complete", fake_complete)
    monkeypatch.setattr(ideas, "generate", fake_ideas)

    b = await briefing.build(session, user, refresh_topics=False, check_mail=True)
    await briefing.push(session, user, b)
    await session.commit()

    assert len(wechat.oa_texts) == 1
    assert b.slides[0]["hello"] == "早上好"
    assert b.slides[0]["user_title"] == "老大"
    sent_text = wechat.oa_texts[0][1]
    assert sent_text.startswith("老大，早上好。")
    assert "📧 顺手看了眼邮箱（1 封要关注）：" in sent_text
    assert "阿里云备案订单处理通知" in sent_text
    assert "回「好」我直接办好" in sent_text
    assert user.last_proactive_at is not None
    await session.refresh(acc)
    assert acc.last_digest_on == "2026-12-21"

    # 聊天记录里保留了 email_digest + proposal_created 卡片
    saved_msg = (await session.execute(
        select(Message).where(Message.user_id == user.id, Message.channel == "push").order_by(Message.id.desc())
    )).scalars().first()
    assert saved_msg is not None
    assert [a["type"] for a in (saved_msg.actions or [])] == ["email_digest", "proposal_created"]

    # 2. 没有新邮件时，早报顺手带一句安心提示
    async def fake_digest_empty(s, u, limit=20):
        return []

    monkeypatch.setattr(mail, "digest_new", fake_digest_empty)
    b2 = await briefing.build(session, user, refresh_topics=False, check_mail=True)
    text2 = briefing.push_text(b2)
    assert text2.startswith("老大，早上好。")
    assert "📧 顺手看过了邮箱，暂无要紧新信。" in text2


async def test_user_merge_preserves_user_title_and_preferences(session, new_user):
    from app.services import users

    # 模拟先关注服务号（primary，无称呼/默认配置）+ 后在小程序引导设了称呼与偏好（secondary）
    primary = await new_user(oa_openid="oa-merge-1", mp_openid=None, user_title=None, agent_name=None, agent_style="gentle")
    secondary = await new_user(
        oa_openid=None,
        mp_openid="mp-merge-2",
        unionid="u-merge-123",
        user_title="老大",
        agent_name="柴柴",
        agent_style="witty",
        briefing_time="08:00",
        reflection_enabled=True,
        reflection_time="22:00",
        quiet_start="23:30",
        quiet_end="07:30",
        step_goal=8000,
    )
    merged = await users.merge(session, primary, secondary)
    await session.commit()
    assert merged.id == primary.id
    assert merged.user_title == "老大"
    assert merged.agent_name == "柴柴"
    assert merged.agent_style == "witty"
    assert merged.briefing_time == "08:00"
    assert merged.reflection_enabled is True
    assert merged.reflection_time == "22:00"
    assert merged.quiet_start == "23:30"
    assert merged.quiet_end == "07:30"
    assert merged.step_goal == 8000


async def test_user_title_in_reminder_nag_and_evening(session, clock, user):
    from app.models import Occurrence, Reminder
    from app.reminders import delivery
    from app.services import evening

    clock.set_local("2026-12-21 21:30")
    user.user_title = "老大"
    r = Reminder(user_id=user.id, title="交材料", kind="notify", at=clock.now, next_fire_at=clock.now, timezone=user.timezone)
    session.add(r)
    await session.flush()
    occ = Occurrence(reminder_id=r.id, user_id=user.id, scheduled_at=clock.now, nag_count=0)
    session.add(occ)
    await session.flush()

    assert delivery.compose_oa(r, occ, True, user_title=user.user_title).startswith("老大，「交材料」还没确认")
    occ.nag_count = 1
    assert delivery.compose_oa(r, occ, True, user_title=user.user_title).startswith("老大，再问一次：")

    text, _ = await evening.compose(session, user, ask=True, facts=[], name="柴柴")
    assert text.startswith("老大，今天过得怎么样")


async def test_audit_fixes_consolidate_settings_proactive_keepalive_and_briefing(session, clock, user, monkeypatch):
    import pytest
    from app.agent import consolidate, proactive, tools
    from app.models import Message, Reminder
    from app.reminders import delivery
    from app.services import briefing, ideas, memory

    # 1. update_settings 支持对话中开关和改时间：早报、晚间小结、主动消息、免打扰
    res, _ = await tools.update_settings(session, user, {
        "briefing": False, "briefing_time": "08:15",
        "reflection": False, "reflection_time": "22:00",
        "proactive": False, "quiet_start": "23:30", "quiet_end": "07:30",
    })
    assert res["ok"] is True
    assert (user.briefing_enabled, user.briefing_time) == (False, "08:15")
    assert (user.reflection_enabled, user.reflection_time) == (False, "22:00")
    assert (user.proactive_enabled, user.quiet_start, user.quiet_end) == (False, "23:30", "07:30")
    with pytest.raises(tools.ToolError):
        await tools.update_settings(session, user, {"briefing_time": "25:99"})

    # 2. proactive.signals 不再重复预告未来 3 小时内的常规提醒
    clock.set_local("2026-12-21 18:20")
    session.add(Reminder(
        user_id=user.id, title="挑圣诞装扮", kind="notify", status="active",
        at=clock.now + timedelta(minutes=40), next_fire_at=clock.now + timedelta(minutes=40), timezone=user.timezone,
    ))
    await session.commit()
    sigs = await proactive.signals(session, user, since=clock.now - timedelta(hours=2))
    assert not any("挑圣诞装扮" in s for s in sigs)

    # 3. delivery.keep_alive_note 在服务号最后 1 条名额时触发（即使文案本身含「回我一句」）
    user.oa_openid = "oa-ka"
    user.oa_subscribed = True
    user.oa_window_opened_at = clock.now - timedelta(hours=1)
    user.oa_window_sent = 4  # window_left == 1
    out_ka = delivery.keep_alive_note(user, "⏰ 吃药\n\n做完回我一句「好了」")
    assert "续满 5 条推送名额" in out_ka
    user.oa_window_sent = 2  # window_left == 3
    assert "续满 5 条推送名额" not in delivery.keep_alive_note(user, "⏰ 吃药")

    # 4. 空待办生成早报时不向模型注入「空着的时间」，避免编造「拖了几天的那件」
    captured_prompts = []

    async def fake_brief_llm(messages, model=None):
        captured_prompts.append(messages[0]["content"])
        return "今天清静，按自己的节奏来。"

    async def fake_ideas(s, u):
        return []

    monkeypatch.setattr(briefing, "_weather", lambda u: __import__("asyncio").sleep(0, result={
        "city": "上海", "text": "晴", "low": 2, "high": 9, "rain_chance": 10
    }))
    monkeypatch.setattr(maildigest.llm, "complete", fake_brief_llm)
    monkeypatch.setattr(ideas, "generate", fake_ideas)
    clock.set_local("2026-12-21 08:05")
    await briefing.build(session, user, refresh_topics=False, check_mail=False)
    assert captured_prompts and "- 空着的时间：" not in captured_prompts[0]
    assert "绝对不要编造" in captured_prompts[0]

    # 5. consolidations 补全 memory 导入后可正常执行不报 NameError
    clock.set_local("2026-12-22 03:05")
    session.add(Message(user_id=user.id, role="user", text="hi", channel="oa", created_at=clock.now - timedelta(hours=2)))
    await session.commit()
    ran = []

    async def fake_bf_emb(s, u):
        ran.append("emb")
        return 0

    async def fake_bf_kw(s, u):
        ran.append("kw")
        return 0

    async def fake_cons(s, u):
        ran.append("cons")
        return {"merged": 0}

    monkeypatch.setattr(memory, "backfill_embeddings", fake_bf_emb)
    monkeypatch.setattr(memory, "backfill_keywords", fake_bf_kw)
    monkeypatch.setattr(consolidate, "consolidate", fake_cons)
    dispatched_fns = []
    monkeypatch.setattr(jobs, "_dispatch", lambda uids, fn, kind: dispatched_fns.append((list(uids), fn, kind)))
    await jobs.consolidations()
    assert len(dispatched_fns) == 1 and user.id in dispatched_fns[0][0]
    await dispatched_fns[0][1](session, user)
    assert ran == ["emb", "kw", "cons"]
    assert user.last_consolidated_on == "2026-12-22"

    # 6. system_prompt 不再注入超过 3 天已过期的 pending 确认卡片
    from app.agent import prompts
    from app.models import Proposal

    session.add(Proposal(
        user_id=user.id, summary="六天前过期卡片", items=[{"tool": "add_list_items", "label": "旧项", "args": {}}],
        created_at=clock.now - timedelta(days=6),
    ))
    session.add(Proposal(
        user_id=user.id, summary="今天的新卡片", items=[{"tool": "add_list_items", "label": "新项", "args": {}}],
        created_at=clock.now - timedelta(hours=2),
    ))
    await session.commit()
    sp = await prompts.system_prompt(session, user, "oa")
    assert "今天的新卡片" in sp
    assert "六天前过期卡片" not in sp
