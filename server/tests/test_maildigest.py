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

    # 模拟早间整理完成后：10:00 未满 3 小时，不跑
    dispatched.clear()
    acc.last_digest_on = "2026-12-18"
    acc.last_checked_at = clock.now
    await session.commit()

    clock.set_local("2026-12-18 10:00")
    await jobs.mail_digests()
    assert dispatched == []

    # 11:40 距 08:35 已超 3 小时：触发白天合批检查
    clock.set_local("2026-12-18 11:40")
    await jobs.mail_digests()
    assert dispatched == [user.id]

    # 23:10 进入免打扰（即使距离上次检查已超 3 小时）：不打扰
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
