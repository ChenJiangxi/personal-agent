"""主动检查：每隔几小时看看有没有值得主动跟用户说的事。

两道关，宁可少打扰：
1. 代码预检（不花模型）：快到点的提醒、等确认的、盯着的事有新结果、摘要里欠用户的回复、快到期的计划、
   很久没进展或步骤逾期的目标、7 天内和明天的生日纪念日、太久没联系的人、发不出去的消息。都没有就跳过。
2. 模型起草一条或回答 NO_REPLY；再用一次短调用判断值不值得此刻打扰，不值得就不发。

发送：服务号窗口里至少还剩 2 条才用（留 1 条给用户自己设的提醒），否则用订阅消息额度，都没有就放进「你不在时」。
"""

import logging
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ConversationSummary, Memory, Message, Occurrence, Reminder, User
from ..reminders import delivery
from ..services import goals, inbox, money, people
from ..timeutil import human_time, to_local, utcnow
from . import llm
from .runner import generate_push

log = logging.getLogger(__name__)


def in_quiet(user: User, when=None) -> bool:
    local = to_local(when or utcnow(), user.timezone)
    hm = local.strftime("%H:%M")
    a, b = user.quiet_start or "23:00", user.quiet_end or "08:00"
    return (a <= hm or hm < b) if a > b else (a <= hm < b)


def quiet_end_utc(user: User):
    """免打扰结束的下一个时刻（UTC）。"""
    from ..timeutil import local_to_utc

    local = to_local(utcnow(), user.timezone).replace(tzinfo=None)
    hh, mm = (int(x) for x in (user.quiet_end or "08:00").split(":"))
    end = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if end <= local:
        end += timedelta(days=1)
    return local_to_utc(end, user.timezone)


async def signals(s: AsyncSession, user: User, since=None) -> list[str]:
    """since：上次主动检查的时间（check 在改写 last_proactive_at 之前取好传进来）。"""
    now = utcnow()
    since = since or user.last_proactive_at or (now - timedelta(hours=6))
    out = []
    soon = (
        await s.execute(
            select(Reminder).where(Reminder.user_id == user.id, Reminder.status == "active",
                                   Reminder.kind.in_(("notify", "habit")),
                                   Reminder.next_fire_at > now, Reminder.next_fire_at <= now + timedelta(hours=3))
            .order_by(Reminder.next_fire_at).limit(5)
        )
    ).scalars().all()
    if soon:
        out.append("接下来 3 小时：" + "；".join(f"{human_time(r.next_fire_at, user.timezone)} {r.title}" for r in soon))
    pending = (
        await s.execute(
            select(func.count()).select_from(Occurrence).where(Occurrence.user_id == user.id, Occurrence.status == "missed",
                                                                Occurrence.scheduled_at >= since)
        )
    ).scalar_one()
    if pending:
        out.append(f"上次之后有 {pending} 个提醒错过了没确认")
    watched = (
        await s.execute(
            select(Reminder).where(Reminder.user_id == user.id, Reminder.kind == "watch",
                                   Reminder.watch_checked_at >= since)
        )
    ).scalars().all()
    for r in watched:
        if r.watch_state and not r.watch_state.startswith("已通知"):
            out.append(f"盯着的「{r.title}」最新：{r.watch_state[:80]}")
    plans = (
        await s.execute(
            select(Memory).where(Memory.user_id == user.id, Memory.status == "active", Memory.kind == "plan",
                                 Memory.valid_until > now, Memory.valid_until <= now + timedelta(hours=36))
        )
    ).scalars().all()
    for m in plans:
        out.append(f"快到期的计划：{m.content}")
    for _gid, text in await goals.stale(s, user):
        out.append(text)
    for _pid, _key, text in await people.signals(s, user):
        out.append(text)
    for _b, _key, text in await money.budget_signals(s, user):
        out.append(text)
    summary = await s.get(ConversationSummary, user.id)
    if summary and "还欠用户的回复：" in summary.summary:
        owed = summary.summary.split("还欠用户的回复：", 1)[1].split("\n", 1)[0].strip()
        if owed and owed not in ("无", "无。"):
            out.append(f"还欠用户的回复：{owed}")
    return out


async def _unstick_goal(s: AsyncSession, user: User) -> str:
    """有卡住的目标、又是会员：推进最该推的那个，返回 goal:<oa|chat|empty|error>；不需要就返回空字符串。"""
    from ..models import Goal
    from ..services import membership
    from . import unstick

    stale = await goals.stale(s, user)
    if not stale or not membership.is_member(user):
        return ""
    gid, text = stale[0]
    uid = user.id
    goal = await s.get(Goal, gid)
    if goal is None:
        return ""
    try:
        result = await unstick.run(s, user, goal, text.split("）：", 1)[-1])
        ch = await unstick.deliver(s, user, goal, result)
    except Exception:  # noqa: BLE001
        log.exception("目标推进失败 user=%s goal=%s", uid, gid)
        await s.rollback()
        await s.refresh(user)  # 回滚后对象过期，下面还要用 user
        ch = "error"
    # 这几个目标这次都算看过了：checkin_days 天内不再拿来推或问
    await goals.mark_checked_in(s, user, [g for g, _ in stale])
    await s.commit()
    return f"goal:{ch}"


async def check(s: AsyncSession, user: User, *, only_people: bool = False) -> str:
    """返回结果说明，便于日志：skipped / no_reply / suppressed / sent:<channel> / inbox。
    only_people：用户 3 天没说话，只提生日纪念日和很久没联系的人，别的不打扰。"""
    # 先取上次检查的时间再改：不然「上次之后错过的提醒」「盯着的事的新结果」永远是空的
    since = user.last_proactive_at or (utcnow() - timedelta(hours=6))
    user.last_proactive_at = utcnow()
    await s.commit()
    sig = [text for _, _, text in await people.signals(s, user)] if only_people else await signals(s, user, since)
    if not sig:
        return "skipped"
    # 会员的目标卡住了：不只问一句，自己往前推一步（查资料、拆小步、出确认卡片），这一轮就只办这件
    if not only_people:
        done = await _unstick_goal(s, user)
        if done:
            return done
    # 很久没进展的目标这次拿去起草了，不管发没发，checkin_days 天内都不再拿它起草
    if not only_people:
        await goals.mark_checked_in(s, user, [gid for gid, _ in await goals.stale(s, user)])
    # 日子一次只标最急的那个：起草时「一次只说一件」，没说到的下次检查再提
    await people.mark_reminded(s, user, (await people.signals(s, user))[:1])
    if not only_people:
        for b, key, _ in await money.budget_signals(s, user):
            b.alerted = key  # 预算提醒每个月每档只提一次
    await s.commit()
    draft = await generate_push(
        s, user,
        "主动检查：下面是代码发现的情况。判断此刻有没有一件值得主动跟用户说的事（提醒他准备、问一个欠着的问题、告诉他盯着的事的变化、"
        "问问很久没动的目标进展到哪了、提醒快到的生日纪念日并问要不要帮着想礼物写祝福、提一句很久没联系的人）。"
        "有生日纪念日的话优先说最近的那个。"
        "有就写一条消息（像朋友发微信，60 字以内，一次只说一件最要紧的）；没有就只输出 NO_REPLY。\n" + "\n".join(f"- {x}" for x in sig),
    )
    if not draft or "NO_REPLY" in draft.upper():
        return "no_reply"
    verdict = await llm.complete(
        [{"role": "user", "content": f"现在是用户当地时间 {to_local(utcnow(), user.timezone):%H:%M}。"
                                     "助理检查时发现：\n" + "\n".join(f"- {x}" for x in sig) +
                                     f"\n它想主动发这条微信给用户：\n「{draft}」\n"
                                     "用户自己让盯的事有了结果、欠用户的回复、快到的生日纪念日，算有用。"
                                     "如果这条对用户有实际用处、而且不是重复或空泛的关心，回答 YES；否则回答 NO。只回答一个词。"}],
        model=llm.cheap_model(),
    )
    from ..services import usage

    await usage.add(s, user, 1)
    await s.commit()
    if "YES" not in (verdict or "").upper():
        return "suppressed"
    from ..services import safety

    ok, _reason = await safety.check_ai_output(user, draft, scene=2)
    if not ok:
        return "suppressed"
    if await delivery.oa_allowed(s, user, "extra") and await delivery.send_oa(s, user, draft):
        s.add(Message(user_id=user.id, role="assistant", text=draft, channel="push"))
        await s.commit()
        return "sent:oa"
    if await delivery.send_mp(s, user, "pages/chat/index",
                              {"title": "有件事想跟你说", "time": f"{to_local(utcnow(), user.timezone):%Y年%m月%d日 %H:%M}",
                               "note": delivery.mp_snippet(draft) or "点开查看"}):
        s.add(Message(user_id=user.id, role="assistant", text=draft, channel="push"))
        await s.commit()
        return "sent:mp"
    await inbox.put(s, user, draft)
    await s.commit()
    return "inbox"

