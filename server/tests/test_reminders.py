"""提醒引擎：到点 → 生成一次 Occurrence → 发出 → 追问 → 错过；确认后不再追问；开始前先叫一次；重复规则。

只换掉微信发送（wechat fixture），引擎本身（worker.tick）和送达逻辑（delivery）都是真的在跑。
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.agent import tools
from app.models import Message, Occurrence, Reminder, SubscriptionCredit
from app.reminders import worker
from app.timeutil import local_to_utc

from .helpers import reload

TZ = "Asia/Shanghai"


async def window_user(new_user, clock, *, sent: int = 0, **kw):
    """服务号 48 小时窗口开着（刚发过消息），窗口里已经发了 sent 条。追问间隔 10 分钟、最多追问 2 次。"""
    return await new_user(oa_openid="oa-openid", oa_subscribed=True, oa_window_opened_at=clock.now,
                          oa_window_sent=sent, nag_interval_min=10, nag_max=2, **kw)


async def one_time(s, user, at: datetime, **kw) -> Reminder:
    kw.setdefault("title", "交房租")
    r = Reminder(user_id=user.id, timezone=user.timezone, at=at, next_fire_at=at, **kw)
    s.add(r)
    await s.commit()
    return r


async def occurrences(s, r: Reminder) -> list[Occurrence]:
    await s.commit()
    q = select(Occurrence).where(Occurrence.reminder_id == r.id).order_by(Occurrence.id)
    return list((await s.execute(q.execution_options(populate_existing=True))).scalars())


async def test_due_reminder_is_sent_nagged_then_missed(session, clock, wechat, new_user):
    user = await window_user(new_user, clock)
    r = await one_time(session, user, clock.now + timedelta(minutes=5))

    await worker.tick()
    assert await occurrences(session, r) == []  # 还没到点

    clock.advance(minutes=5)
    await worker.tick()
    [occ] = await occurrences(session, r)
    assert (occ.status, occ.last_channel, occ.nag_count) == ("sent", "oa", 0)
    assert occ.next_nag_at == clock.now + timedelta(minutes=10)
    r = await reload(session, r)
    assert (r.status, r.next_fire_at) == ("finished", None)  # 一次性的，用掉了
    assert len(wechat.oa_texts) == 1 and "交房租" in wechat.oa_texts[0][1]

    clock.advance(minutes=5)
    await worker.tick()
    assert len(wechat.oa_texts) == 1  # 间隔没到，不追问

    for n in (1, 2):
        clock.advance(minutes=5 if n == 1 else 10)
        await worker.tick()
        occ = await reload(session, occ)
        assert (occ.status, occ.nag_count) == ("sent", n)
    assert len(wechat.oa_texts) == 3

    clock.advance(minutes=10)
    await worker.tick()
    occ = await reload(session, occ)
    assert (occ.status, occ.next_nag_at) == ("missed", None)
    assert len(wechat.oa_texts) == 3  # 追问次数用完，记成错过，不再发

    pushed = (await session.execute(select(Message).where(Message.occurrence_id == occ.id))).scalars().all()
    assert len(pushed) == 3 and all(m.channel == "push" for m in pushed)  # 发出去的都进了聊天记录


async def test_confirming_stops_nags(session, clock, wechat, new_user):
    user = await window_user(new_user, clock)
    r = await one_time(session, user, clock.now)
    await worker.tick()
    [occ] = await occurrences(session, r)
    assert occ.status == "sent"

    await tools.confirm(session, user, occ)  # 小程序按钮和模型工具共用这一个
    await session.commit()

    for _ in range(3):
        clock.advance(minutes=10)
        await worker.tick()
    occ = await reload(session, occ)
    assert (occ.status, occ.nag_count, occ.next_nag_at) == ("confirmed", 0, None)
    assert len(wechat.oa_texts) == 1


async def test_reminder_without_confirm_goes_straight_to_done(session, clock, wechat, new_user):
    user = await window_user(new_user, clock)
    r = await one_time(session, user, clock.now, require_confirm=False)
    await worker.tick()
    [occ] = await occurrences(session, r)
    assert (occ.status, occ.next_nag_at) == ("done", None)

    clock.advance(minutes=30)
    await worker.tick()
    assert len(wechat.oa_texts) == 1


async def test_reminder_with_no_channel_is_undelivered(session, clock, wechat, user):
    # 没有服务号窗口、也没有订阅额度：记成未送达，不追问
    r = await one_time(session, user, clock.now)
    await worker.tick()
    [occ] = await occurrences(session, r)
    assert occ.status == "undelivered"
    assert wechat.oa_texts == [] and wechat.mp_msgs == []


# ---------- 开始前先叫一次 ----------

async def test_heads_up_is_sent_once_before_start(session, clock, wechat, new_user):
    user = await window_user(new_user, clock)
    r = await one_time(session, user, clock.now + timedelta(minutes=30), title="周会",
                       lead_min=10, lead_note="检查一下耳机")

    await worker.tick()
    assert wechat.oa_texts == []  # 离开始还有 30 分钟，没到提前量

    clock.advance(minutes=20)
    await worker.tick()
    assert len(wechat.oa_texts) == 1
    text = wechat.oa_texts[0][1]
    assert "还有 10 分钟" in text and "周会" in text and "检查一下耳机" in text
    r = await reload(session, r)
    assert r.lead_sent_for == r.next_fire_at

    clock.advance(minutes=5)
    await worker.tick()
    assert len(wechat.oa_texts) == 1  # 同一次只叫一声

    clock.advance(minutes=5)
    await worker.tick()
    assert len(wechat.oa_texts) == 2 and wechat.oa_texts[1][1].startswith("⏰ 周会")  # 正点那条照常


async def test_no_heads_up_once_start_has_passed(session, clock, wechat, new_user):
    # 比如服务停了一阵，提前量那段时间错过了：开始时间已过就只发正点那条，不补「还有 N 分钟」
    user = await window_user(new_user, clock)
    await one_time(session, user, clock.now - timedelta(minutes=1), title="周会", lead_min=10)
    await worker.tick()
    assert len(wechat.oa_texts) == 1
    assert "还有" not in wechat.oa_texts[0][1]


async def test_heads_up_skipped_when_created_inside_lead_window(session, clock, wechat, new_user):
    # 14:55 设 15:00 的会、要提前 10 分钟：这一次已经来不及提前叫，直接标成叫过
    user = await window_user(new_user, clock)
    at = (clock.now_local(TZ) + timedelta(minutes=6)).strftime("%Y-%m-%d %H:%M")
    result, _ = await tools.create_reminder(session, user, {"title": "周会", "at": at, "remind_before_min": 10})
    await session.commit()
    r = await session.get(Reminder, result["reminder_id"])
    assert r.lead_sent_for == r.next_fire_at

    await worker.tick()
    assert wechat.oa_texts == []


@pytest.mark.parametrize(
    "window_sent, mp_credits, channel",
    [
        (3, 5, "oa"),   # 窗口还剩 2 条：用服务号
        (4, 3, "mp"),   # 窗口只剩 1 条（留给正点那条）：改用订阅消息
        (4, 1, None),   # 订阅额度也只剩 1 次（留给正点那条）：不叫
    ],
)
async def test_heads_up_channel_leaves_room_for_the_main_reminder(
    session, clock, wechat, new_user, settings, window_sent, mp_credits, channel
):
    user = await window_user(new_user, clock, sent=window_sent)
    session.add(SubscriptionCredit(user_id=user.id, template_id=settings.mp_reminder_template_id, credits=mp_credits))
    r = await one_time(session, user, clock.now + timedelta(minutes=10), title="周会", lead_min=10)

    await worker.tick()

    assert len(wechat.oa_texts) == (1 if channel == "oa" else 0)
    assert len(wechat.mp_msgs) == (1 if channel == "mp" else 0)
    credit = await reload(session, (await session.execute(
        select(SubscriptionCredit).where(SubscriptionCredit.user_id == user.id))).scalar_one())
    assert credit.credits == mp_credits - (1 if channel == "mp" else 0)
    r = await reload(session, r)
    assert r.lead_sent_for == r.next_fire_at  # 发没发出去都只试这一次


# ---------- 重复提醒的下一次 ----------

@pytest.mark.parametrize(
    "freq, fired_at, expected_next",
    [
        ("daily", "2026-12-10 08:00", "2026-12-11 08:00"),
        ("workdays", "2026-12-11 08:00", "2026-12-14 08:00"),  # 周五 → 下周一
        ("workdays", "2026-12-31 08:00", "2027-01-04 08:00"),  # 元旦放假三天，跳过
        ("workdays", "2027-01-29 08:00", "2027-01-31 08:00"),  # 周日调休上班，照常叫
    ],
)
async def test_repeat_rule_sets_next_fire_at(session, clock, wechat, user, freq, fired_at, expected_next):
    clock.set_local(fired_at)
    clock.advance(seconds=20)  # 引擎每 15 秒一轮，到点后稍晚一点扫到
    rule = {"freq": freq, "time": "08:00", "weekdays": None, "day": None}
    r = Reminder(user_id=user.id, title="打卡", timezone=TZ, repeat=rule,
                 next_fire_at=local_to_utc(datetime.fromisoformat(fired_at), TZ))
    session.add(r)
    await session.commit()

    await worker.tick()

    r = await reload(session, r)
    assert r.status == "active"
    assert r.next_fire_at == local_to_utc(datetime.fromisoformat(expected_next), TZ)
    [occ] = await occurrences(session, r)
    assert occ.scheduled_at == local_to_utc(datetime.fromisoformat(fired_at), TZ)


# ---------- 提醒文案相对日期词防矛盾校验 ----------

async def test_reminder_rejects_contradictory_or_relative_date_words(session, clock, user):
    from app.agent import tools_more

    clock.set_local("2026-12-19 15:00")
    user.member_until = datetime(2027, 1, 1)
    at = "2026-12-19 20:00"

    # 1. 标题「今晚截止」+ 备注「明天 20:00 截止」直接拦截
    with pytest.raises(tools.ToolError, match="互相矛盾"):
        await tools.create_reminder(session, user, {
            "title": "上海市青年 OPC 大赛报名今晚截止",
            "at": at,
            "note": "明天 20:00 截止，材料发 shqncyjy@188.com",
        })

    # 2. 一次性普通提醒在标题或备注中使用相对日期词一律拦截
    with pytest.raises(tools.ToolError, match="相对日期词"):
        await tools.create_reminder(session, user, {
            "title": "上海市青年 OPC 大赛报名",
            "at": "2026-12-20 09:00",
            "note": "今晚 20:00 就截止",
        })

    # 3. 改用纯事项名 + 具体月日通过
    res, _ = await tools.create_reminder(session, user, {
        "title": "上海市青年 OPC 大赛报名",
        "at": at,
        "note": "12月20日 20:00 截止，材料发 shqncyjy@188.com",
    })
    assert res["ok"] is True

    # 4. 重复型 agent 提醒（如每日「明日天气」）不受误伤，但互相矛盾仍拦截
    res_agent, _ = await tools.create_reminder(session, user, {
        "title": "明日天气",
        "repeat": {"freq": "daily", "time": "20:00"},
        "kind": "agent",
        "prompt": "汇报明天天气",
    })
    assert res_agent["ok"] is True

    with pytest.raises(tools.ToolError, match="互相矛盾"):
        await tools.create_reminder(session, user, {
            "title": "今晚复盘",
            "note": "明天再补",
            "repeat": {"freq": "daily", "time": "21:00"},
        })

    # 5. update_reminder 修改文案含相对词会被拦且不污染原记录；仅改时间（小程序 retime）不阻塞旧记录
    legacy = await one_time(session, user, clock.now + timedelta(hours=5), title="旧提醒", note="今晚截止")
    with pytest.raises(tools.ToolError, match="相对日期词"):
        await tools.update_reminder(session, user, {"reminder_id": legacy.id, "title": "明天截止"})
    assert legacy.title == "旧提醒"
    ok_retime, _ = await tools.update_reminder(session, user, {"reminder_id": legacy.id, "at": "2026-12-20 10:00"})
    assert ok_retime["ok"] is True

    # 6. propose_actions 在生成确认卡片阶段即校验提醒文案
    with pytest.raises(tools.ToolError, match="相对日期词"):
        await tools_more.propose_actions(session, user, {
            "summary": "帮你设提醒",
            "actions": [{
                "tool": "create_reminder",
                "label": "设提醒：OPC 报名",
                "args": {"title": "OPC 报名今晚截止", "at": at},
            }],
        })
