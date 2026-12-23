"""后台作业：每分钟一轮，和提醒引擎分开跑，模型调用慢也不耽误提醒准点。

- 后台回顾：累计几条用户消息，或聊完空闲 30 分钟 → 沉淀记忆、存技能、压缩对话
- 夜间整理：用户当地 03:00，当天活跃过的用户
- 主动检查：活跃时段、3 天内说过话、距上次检查够久、不在免打扰
- 后台任务：排队的任务并发跑，做完推送结果卡片
- 早报：用户当地的早报时间（默认 07:30），近 14 天用过的用户；先想当天的点子，再生成早报并推一条
- 固定支出：到提醒那天的 09:00 推一条；过了到期日自动顺延到下一期（自动续费的同时记一笔账）
- 邮箱整理：连了邮箱、开了每天整理的用户，到设定时间（默认 08:30）挑出要处理的邮件推一条
- 外部服务（MCP）：每 10 分钟刷新一次工具列表
- 法定节假日：每天看一次今年和明年的安排公布了没有，拿到新数据就重算「工作日」提醒
- 晚间复盘：各自的复盘时间（默认 21:30）后 2 小时内，服务号窗口开着就问一句今天怎么样
- 自动化：到点的定时自动化排上；有邮件类自动化的每 5 分钟看一次新邮件（最多 3 个邮箱同时看）；
  排着的运行放到后台办（最多 2 个用户同时，不占用户的聊天锁）
- 清理：每小时删 30 天前的工具调用记录、60 天前的自动化运行记录、14 天前的全链路记录

单实例运行；用户正在对话时（锁被占）跳过这个用户，下一轮再来。
"""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import func, or_, select

from . import db
from .agent import consolidate, maildigest, mcp_tools, proactive, review, runner
from .config import get_settings
from .locks import spawn, user_lock
from .models import Message, Person, Task, User
from .reminders import delivery
from .services import membership
from .services.tasks import task_out
from .timeutil import to_local, utcnow

log = logging.getLogger(__name__)
INTERVAL = 60
_running_tasks: set[int] = set()
_running_auto: set[int] = set()
_polling: set[int] = set()
_topic_running: set[int] = set()
_web_running: set[int] = set()
_rec_running: set[int] = set()
_last_prune = 0.0


async def run(stop: asyncio.Event) -> None:
    log.info("后台作业启动")
    try:
        from .services import automations as auto

        async with db.session() as s:
            await auto.reset_stuck(s)
    except Exception:  # noqa: BLE001
        log.exception("整理上次中断的自动化出错")
    while not stop.is_set():
        for step in (reviews, consolidations, tasks, automation_jobs, web_checks, recording_jobs,
                     topic_refreshes, briefings, proactive_checks, reflections, mail_digests, bill_checks,
                     member_expiry_checks, mcp_tools.refresh, holiday_refresh, pay_checks, prune):
            try:
                await step()
            except Exception:  # noqa: BLE001
                log.exception("后台作业 %s 出错", step.__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=INTERVAL)
        except TimeoutError:
            pass


async def automation_jobs() -> None:
    from .models import Automation, MailAccount
    from .services import automations as auto

    async with db.session() as s:
        await auto.enqueue_schedules(s)
        rows = (await s.execute(select(Automation.user_id, Automation.trigger).where(Automation.enabled.is_(True)))).all()
        email_users = {uid for uid, t in rows if (t or {}).get("type") == "email"}
        due = []
        if email_users:
            # 到点该看的邮箱：按上次看的时间排，最久没看的先来（不会总是只轮到编号小的那些人）
            due = (await s.execute(
                select(MailAccount.user_id).where(
                    MailAccount.user_id.in_(email_users),
                    or_(MailAccount.auto_checked_at.is_(None),
                        MailAccount.auto_checked_at < utcnow() - auto.EMAIL_EVERY))
                .order_by(MailAccount.auto_checked_at.is_not(None), MailAccount.auto_checked_at).limit(20)
            )).scalars().all()
        queued = await auto.queued_users(s)
    for uid in due:
        if len(_polling) >= 3:
            break
        if uid not in _polling:
            _polling.add(uid)
            spawn(_poll_mail(uid), name=f"automail:{uid}")
    for uid in queued:
        if len(_running_auto) >= 2:
            break
        if uid not in _running_auto:
            _running_auto.add(uid)
            spawn(_run_automations(uid), name=f"auto:{uid}")


async def _poll_mail(user_id: int) -> None:
    """看新邮件不占用户的聊天锁，也不在主循环里等 IMAP：慢的邮箱不耽误早报和别人。"""
    from .services import automations as auto

    try:
        async with db.session() as s:
            user = await s.get(User, user_id)
            if user is not None and membership.is_member(user):  # 自动化只给会员
                n = await auto.poll_email(s, user)
                if n:
                    log.info("用户 %s 新邮件触发了 %s 次自动化", user_id, n)
    except Exception:  # noqa: BLE001  邮箱连不上不耽误别人
        log.warning("用户 %s 看新邮件出错", user_id, exc_info=True)
    finally:
        _polling.discard(user_id)


async def _run_automations(user_id: int) -> None:
    """一个用户排着的运行，一次最多办 3 个（按先后），剩下的下一轮再来。
    不拿用户的聊天锁（一次可能要几分钟），同一个用户同时只有一批在办；和后台任务一样各用各的会话。"""
    from .models import AutomationRun
    from .services import automations as auto

    try:
        async with db.session() as s:
            user = await s.get(User, user_id)
            if user is None:
                return
            ids = (await s.execute(select(AutomationRun.id).where(
                AutomationRun.user_id == user_id, AutomationRun.status == "queued").order_by(AutomationRun.id).limit(3)
            )).scalars().all()
            for rid in ids:
                run = await s.get(AutomationRun, rid)
                if run is None or run.status != "queued":
                    continue
                try:
                    from . import tracing

                    async with tracing.trace("automation", user.id, (run.trigger_text or "")[:60]):
                        await auto.execute(s, user, run)
                except Exception:  # noqa: BLE001
                    log.exception("自动化运行 %s 出错", rid)
                    await s.rollback()
                    await s.refresh(user)
                    run = await s.get(AutomationRun, rid)
                    if run is not None and run.status in ("queued", "running"):
                        run.status, run.summary, run.finished_at = "failed", "办的时候出错了", utcnow()
                        await s.commit()
    finally:
        _running_auto.discard(user_id)


async def pay_checks() -> None:
    """会员订单：发货通知可能丢，没到账的单定时去微信查一次。"""
    if not membership.pay_ready():
        return
    async with db.session() as s:
        n = await membership.reconcile(s)
    if n:
        log.info("查了 %s 笔没到账的会员订单", n)


async def member_expiry_checks() -> None:
    """会员到期前 1 天提醒：仅在服务号 48h 客服窗口已打开时温和提示最多 1 次。"""
    if not membership.enabled():
        return
    now = utcnow()
    horizon = now + timedelta(days=membership.EXPIRY_REMIND_DAYS)
    async with db.session() as s:
        uids = (
            await s.execute(
                select(User.id).where(
                    User.member_until.is_not(None),
                    User.member_until > now,
                    User.member_until <= horizon,
                    User.oa_openid.is_not(None),
                    User.oa_subscribed.is_(True),
                    User.oa_window_opened_at.is_not(None),
                    User.oa_window_opened_at >= now - delivery.WINDOW,
                    User.oa_window_sent < delivery.WINDOW_MAX,
                    or_(
                        User.member_expiry_reminded_until.is_(None),
                        User.member_expiry_reminded_until < User.member_until,
                    ),
                ).limit(30)
            )
        ).scalars().all()
    for uid in uids:
        try:
            await _with_user(uid, membership.remind_expiring_user, kind="member_expiry")
        except Exception:  # noqa: BLE001
            log.exception("用户 %s 会员到期前提醒出错", uid)


async def prune() -> None:
    global _last_prune
    import time

    from sqlalchemy import delete

    from .models import (Activity, AutomationRun, Briefing, ChatRequest, LoginEvent, Occurrence, OrderArchive, ProductEvent,
                         ToolCall, Trace)

    if time.time() - _last_prune < 3600:
        return
    _last_prune = time.time()
    async with db.session() as s:
        await s.execute(delete(ToolCall).where(ToolCall.created_at < utcnow() - timedelta(days=30)))
        # 只增不减的几张表：过了用得到的时间就删（回顾图表最多看一年）
        old = utcnow() - timedelta(days=400)
        await s.execute(delete(Occurrence).where(Occurrence.scheduled_at < old,
                                                 Occurrence.status.in_(("done", "confirmed", "missed", "undelivered", "skipped", "cancelled"))))
        await s.execute(delete(Activity).where(Activity.created_at < utcnow() - timedelta(days=180)))
        await s.execute(delete(Briefing).where(Briefing.day < (utcnow() - timedelta(days=60)).strftime("%Y-%m-%d")))
        # 聊天去重记录存着整段流式回复，只用于断线重试；3 天后没用了（还在跑的不动）
        await s.execute(delete(ChatRequest).where(ChatRequest.created_at < utcnow() - timedelta(days=3),
                                                  ChatRequest.status != "running"))
        # 记忆：过期的计划和事件、很久没用到的不重要的事收起来（不删）
        from .services import memory

        n = await memory.archive_stale(s)
        if n:
            log.info("收起了 %s 条记忆", n)
        # 全链路记录：明细随记录一起删（外键级联）
        await s.execute(delete(Trace).where(Trace.started_at < utcnow() - timedelta(days=get_settings().trace_retention_days)))
        await s.execute(delete(AutomationRun).where(AutomationRun.created_at < utcnow() - timedelta(days=60),
                                                    AutomationRun.status.in_(("done", "failed", "skipped"))))
        # 登录记录法定留存不少于六个月；注销用户留下的交易记录自交易完成起不少于三年（多留一个月余量）
        await s.execute(delete(LoginEvent).where(LoginEvent.created_at < utcnow() - timedelta(days=190)))
        await s.execute(delete(ProductEvent).where(ProductEvent.created_at < utcnow() - timedelta(days=400)))
        await s.execute(delete(OrderArchive).where(OrderArchive.created_at < utcnow() - timedelta(days=3 * 365 + 30)))
        await s.commit()


async def web_checks() -> None:
    """盯网页的自动化：到了各自的间隔就看一次，有变化才排运行。最多 3 个同时，放在后台任务里，不拖主循环。"""
    from .models import Automation
    from .services import automations as auto

    async with db.session() as s:
        rows = (await s.execute(select(Automation).where(Automation.enabled.is_(True)))).scalars().all()
    due = [a for a in rows if auto.web_due(a) and a.id not in _web_running]
    for a in due:
        if len(_web_running) >= 3:
            break
        _web_running.add(a.id)

        async def go(aid=a.id, uid=a.user_id):
            from . import tracing

            try:
                async with db.session() as s:
                    a2, user = await s.get(Automation, aid), await s.get(User, uid)
                    if a2 is not None and user is not None and a2.enabled and membership.is_member(user):
                        async with tracing.trace("webcheck", uid, (a2.trigger or {}).get("watch", "")[:60]):
                            fired = await auto.check_web(s, user, a2)
                        if fired:
                            log.info("自动化 %s 盯的网页变了", aid)
            except Exception:  # noqa: BLE001
                log.warning("自动化 %s 看网页出错", aid, exc_info=True)
            finally:
                _web_running.discard(aid)

        spawn(go(), name=f"web:{a.id}")


async def recording_jobs() -> None:
    """录完的录音：逐段转文字、整理成纪要。最多 2 段录音同时整理。"""
    from .models import Recording
    from .services import recordings

    async with db.session() as s:
        ids = (await s.execute(select(Recording.id, Recording.user_id).where(Recording.status == "processing")
                               .order_by(Recording.id).limit(5))).all()
    for rid, uid in ids:
        if rid in _rec_running or len(_rec_running) >= 2:
            continue
        _rec_running.add(rid)

        async def go(rid=rid, uid=uid):
            from . import tracing

            try:
                async with db.session() as s:
                    r, user = await s.get(Recording, rid), await s.get(User, uid)
                    if r is None or user is None or r.status != "processing":
                        return
                    try:
                        async with tracing.trace("recording", uid, r.title or "录音"):
                            await recordings.process(s, user, r)
                    except Exception as e:  # noqa: BLE001
                        log.warning("录音 %s 整理失败：%s", rid, e.__class__.__name__, exc_info=True)
                        await s.rollback()
                        r = await s.get(Recording, rid)
                        if r is not None:
                            r.status, r.finished_at = "failed", utcnow()
                            r.error = (str(e) if isinstance(e, ValueError) else "转文字或整理时出错了")[:200]
                            await s.commit()
            finally:
                _rec_running.discard(rid)

        spawn(go(), name=f"rec:{rid}")


async def topic_refreshes() -> None:
    """关注的话题：早报前 2 小时内（没开早报的按 07:30 算）各查一次，放在后台任务里跑，最多 3 个人同时，
    不占用户锁、不拖住这一轮别的作业。早报生成时直接用查好的结果。"""
    from .models import Topic
    from .services import topics
    from .timeutil import now_local

    async with db.session() as s:
        uids = set((await s.execute(select(Topic.user_id).where(Topic.enabled.is_(True)).distinct())).scalars().all())
        users = (await s.execute(select(User).where(User.id.in_(uids)))).scalars().all() if uids else []
    for u in users:
        if u.id in _topic_running or len(_topic_running) >= 3 or not membership.is_member(u):
            continue
        local = now_local(u.timezone)
        hh, mm = (int(x) for x in ((u.briefing_time if u.briefing_enabled else "07:30") or "07:30").split(":"))
        at = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if local < at - timedelta(hours=2):
            continue  # 还没到；之后一整天里每分钟看一次，今天查过的会直接跳过
        _topic_running.add(u.id)

        async def go(uid=u.id):
            try:
                async with db.session() as s:
                    user = await s.get(User, uid)
                    if user is not None:
                        from . import tracing

                        async with tracing.trace("topic", uid, "每天查一次"):
                            await topics.refresh_due(s, user, budget=90)
            except Exception:  # noqa: BLE001
                log.warning("用户 %s 话题刷新出错", uid, exc_info=True)
            finally:
                _topic_running.discard(uid)

        spawn(go(), name=f"topics:{u.id}")


async def reflections() -> None:
    """晚间小结：到了各自的时间（之后 2 小时内）、近 14 天说过话、不在免打扰，发今天的小结，最后问一句今天怎么样。"""
    from .services import journal

    now = utcnow()
    async with db.session() as s:
        active = set((await s.execute(select(Message.user_id).where(
            Message.role == "user", Message.created_at >= now - timedelta(days=14)).distinct())).scalars().all())
        users = (await s.execute(select(User).where(User.id.in_(active), User.reflection_enabled.is_(True)))).scalars().all()
    # 晚间主动来问是会员功能；日记页自己写不受影响
    due = [u.id for u in users if membership.is_member(u) and journal.due(u) and not proactive.in_quiet(u)]

    async def go(s, user):
        if journal.due(user):  # 拿到锁以后再看一次，免得重复问
            sent = await journal.ask(s, user)
            log.info("用户 %s 晚间小结%s", user.id, "已发" if sent else "跳过（服务号窗口没开或没什么可说）")

    _dispatch(_pick_ready(due, "reflection", 20), go, "reflection")


async def mail_digests() -> None:
    from .models import Briefing, MailAccount
    from .services import briefing

    st = get_settings()
    now = utcnow()
    interval = timedelta(minutes=max(5, st.mail_digest_every_min))
    async with db.session() as s:
        rows = (
            await s.execute(select(MailAccount, User).join(User, User.id == MailAccount.user_id)
                            .where(MailAccount.digest.is_(True)))
        ).all()
        pushed_today = set((await s.execute(select(Briefing.user_id, Briefing.day).where(
            Briefing.pushed.is_(True), Briefing.day >= (now - timedelta(days=2)).strftime("%Y-%m-%d")))).all())
        briefing_active = set((await s.execute(select(Message.user_id).where(
            Message.role == "user", Message.created_at >= now - timedelta(days=14)).distinct())).scalars().all())
    due_morning: set[int] = set()
    due: list[int] = []
    for acc, u in rows:
        if not membership.is_member(u) or proactive.in_quiet(u):
            continue
        local = to_local(now, u.timezone)
        today_s = local.strftime("%Y-%m-%d")
        hhmm = local.strftime("%H:%M")
        digest_time = acc.digest_time or "08:30"
        # 今日早报即将发出（14 天内活跃且开启了早报、处于早报窗口尚未推送）：交给早报一并检查，避免连发两条
        if (u.briefing_enabled and u.id in briefing_active and briefing.in_push_window(u)
                and (u.id, today_s) not in pushed_today):
            continue
        if acc.last_digest_on != today_s:
            if hhmm < digest_time:
                continue
            due_morning.add(u.id)
            due.append(u.id)
        elif acc.last_checked_at is None or now - acc.last_checked_at >= interval:
            due.append(u.id)

    async def go(s, user):
        outcome = await maildigest.run(s, user, is_morning=user.id in due_morning)
        log.info("用户 %s 邮箱整理：%s", user.id, outcome)

    _dispatch(_pick_ready(due, "maildigest", 5), go, "maildigest")


async def briefings() -> None:
    from .models import Briefing
    from .services import briefing

    now = utcnow()
    async with db.session() as s:
        active = set((await s.execute(select(Message.user_id).where(
            Message.role == "user", Message.created_at >= now - timedelta(days=14)).distinct())).scalars().all())
        users = (await s.execute(select(User).where(User.id.in_(active), User.briefing_enabled.is_(True)))).scalars().all()
        # 已经推过的（用户, 当地日期）：按各自时区的「今天」排除，免得每分钟重复检查、挤掉还没推的人
        pushed = set((await s.execute(select(Briefing.user_id, Briefing.day).where(
            Briefing.pushed.is_(True), Briefing.day >= (now - timedelta(days=2)).strftime("%Y-%m-%d")))).all())
    due = []
    for u in users:
        if (u.id, briefing.today_str(u)) in pushed:
            continue
        if not u.briefing_enabled or not membership.is_member(u):
            continue
        if not briefing.in_push_window(u) or proactive.in_quiet(u):
            continue
        due.append(u.id)

    async def go(s, user):
        b = await briefing.today(s, user)
        if b is not None and b.pushed:
            return
        if b is None or not b.slides:
            b = await briefing.build(s, user, check_mail=True)
            await s.commit()  # 先存早报，再推送
        sent = await briefing.push(s, user, b)
        await s.commit()
        log.info("用户 %s 早报%s", user.id, "已推送" if sent else "已生成（未推送）")

    _dispatch(_pick_ready(due, "briefing", 30), go, "briefing")


async def bill_checks() -> None:
    from datetime import date, datetime

    from .models import Bill

    async with db.session() as s:
        rows = (await s.execute(select(Bill.id, Bill.user_id, Bill.next_due, Bill.remind_days_before,
                                       Bill.last_reminded))).all()
        user_map = {}
        if rows:
            uids = {uid for _bid, uid, *_ in rows}
            user_map = {u.id: u for u in (await s.execute(select(User).where(User.id.in_(uids)))).scalars().all()}
    due_users = set()
    now_utc = utcnow()
    for _bid, uid, next_due, before, reminded in rows:
        u = user_map.get(uid)
        tz = (u.timezone if u else None) or "Asia/Shanghai"
        local = to_local(now_utc, tz)
        left = (date.fromisoformat(next_due) - local.date()).days
        if left < 0:
            due_users.add(uid)  # 已过期顺延静默处理，不受免打扰限制
        elif local.hour >= 9 and left <= before and reminded != next_due and (u is None or not proactive.in_quiet(u, now_utc)):
            due_users.add(uid)

    async def go(s, user):
        from .agent.proactive import in_quiet
        from .services import inbox, money
        from .timeutil import local_to_utc

        from .models import Bill

        today = to_local(utcnow(), user.timezone).date()
        for bid in [b.id for b in await money.bills(s, user)]:
            b = await s.get(Bill, bid)  # 每项单独取：前一项出错回滚后，旧对象会过期
            if b is None:
                continue
            try:
                due = date.fromisoformat(b.next_due)
                if due < today:
                    # 过了到期日：每轮只顺延一期；自动续费的按到期日记一笔账（金额为 0 的不记）
                    spent_at = local_to_utc(datetime(due.year, due.month, due.day, 9), user.timezone)
                    if b.auto_renew:
                        await money.mark_paid(s, user, b, record_expense=True, spent_at=spent_at)
                    else:
                        money.advance(b)
                    await s.commit()
                    continue
                left = (due - today).days
                if (to_local(utcnow(), user.timezone).hour < 9 or left > b.remind_days_before
                        or b.last_reminded == b.next_due or in_quiet(user)):
                    continue
                b.last_reminded = b.next_due
                await s.commit()  # 先记下提醒过，推送后出错也不会下一分钟再推一次
                o = money.bill_out(b, user)
                when = "今天" if left == 0 else ("明天" if left == 1 else f"{left} 天后（{o['next_due_text']}）")
                text = f"{when}{'会自动扣' if b.auto_renew else '要交'}{b.name} {o['amount']:g} 元。"
                if b.auto_renew:
                    text += "不想续了记得提前取消。"
                channel = await delivery.send_free(
                    s, user, delivery.fit_oa(text, delivery.mp_link("看固定支出", "pages/money/index")),
                    "pages/money/index",
                    {"title": delivery.mp_snippet(f"{b.name} {o['amount']:g} 元"), "time": f"{due:%Y年%m月%d日} 09:00",
                     "note": delivery.mp_snippet(f"{when}{'自动扣款，注意余额' if b.auto_renew else '到期应交，点开查看'}")},
                    record_always=True, kind="digest", ai=False,
                )
                if channel is None:
                    await inbox.put(s, user, text)
                await s.commit()
            except Exception:  # noqa: BLE001  一项出错不影响别的账单和别的用户
                log.exception("用户 %s 固定支出 %s 处理出错", user.id, bid)
                await s.rollback()
                await s.refresh(user)

    for uid in list(due_users)[:20]:
        try:
            await _with_user(uid, go, kind="bills")
        except Exception:  # noqa: BLE001  一个人的账单出错不耽误后面的人
            log.exception("用户 %s 固定支出检查出错", uid)


async def holiday_refresh() -> None:
    from .models import Reminder
    from .reminders import holidays
    from .reminders.schedule import next_fire

    if not await holidays.refresh():
        return
    now = utcnow()
    async with db.session() as s:
        rows = (
            await s.execute(select(Reminder).where(Reminder.status == "active", Reminder.repeat.isnot(None)))
        ).scalars().all()
        n = 0
        for r in rows:
            if (r.repeat or {}).get("freq") == "workdays":
                r.next_fire_at = next_fire(r.repeat, r.timezone, now)
                n += 1
        await s.commit()
    log.info("节假日数据更新，重算了 %s 个工作日提醒", n)


# 要调模型的按人作业（早报、复盘、主动检查、回顾、整理、邮箱整理）：各自放到后台跑，全局最多 JOB_CONCURRENCY 个同时，
# 不在主循环里一个接一个地等模型（一轮能拖十几分钟，后台任务、补单都排不上）。同一个人同一种作业同时只跑一个；
# 出错的人隔 FAIL_COOLDOWN 秒再试，不每分钟重试、也不拖住排在后面的人。
JOB_CONCURRENCY = 4
FAIL_COOLDOWN = 1800
_job_sem: asyncio.Semaphore | None = None
_inflight: set[tuple[str, int]] = set()
_cooldown: dict[tuple[str, int], float] = {}


def _pick_ready(uids, kind: str, limit: int) -> list[int]:
    """按上限挑选本轮可派发的用户：先跳过在途、冷却中或正被锁住的用户，避免队头拥堵饿死后面的人。"""
    import time

    now = time.monotonic()
    picked: list[int] = []
    for uid in uids:
        key = (kind, uid)
        if key in _inflight or _cooldown.get(key, 0) > now or user_lock(uid).locked():
            continue
        picked.append(uid)
        if len(picked) >= limit:
            break
    return picked


def _dispatch(uids, fn, kind: str) -> None:
    import time

    global _job_sem
    if _job_sem is None:
        _job_sem = asyncio.Semaphore(JOB_CONCURRENCY)
    now = time.monotonic()
    for uid in uids:
        key = (kind, uid)
        if key in _inflight or _cooldown.get(key, 0) > now:
            continue
        _inflight.add(key)

        async def go(uid=uid, key=key):
            try:
                async with _job_sem:
                    await _with_user(uid, fn, kind=kind)
            except Exception:  # noqa: BLE001
                log.exception("后台作业 %s 用户 %s 出错", kind, uid)
                _cooldown[key] = time.monotonic() + FAIL_COOLDOWN
            finally:
                _inflight.discard(key)

        spawn(go(), name=f"{kind}:{uid}")


async def _with_user(user_id: int, fn, kind: str = "job") -> None:
    """拿用户锁跑一件事；整件事记一条全链路记录（kind 区分是哪种后台作业）。"""
    from . import tracing

    lock = user_lock(user_id)
    if lock.locked():
        return
    async with lock:
        async with db.session() as s:
            user = await s.get(User, user_id)
            if user is not None:
                async with tracing.trace(kind, user_id):
                    await fn(s, user)


async def reviews() -> None:
    st = get_settings()
    now = utcnow()
    async with db.session() as s:
        rows = (
            await s.execute(
                select(Message.user_id, func.count(), func.max(Message.created_at))
                .join(User, User.id == Message.user_id)
                # 只看最近两天：不加时间条件每分钟都要扫一遍整张消息表
                .where(Message.id > User.last_review_msg_id, Message.role == "user",
                       Message.created_at >= now - timedelta(days=2))
                .group_by(Message.user_id)
            )
        ).all()
    due = [uid for uid, n, last in rows if n >= st.review_every_msgs or (n >= 1 and last and now - last > timedelta(hours=2))]
    _dispatch(_pick_ready(due, "review", 10), review.review, "review")


async def consolidations() -> None:
    now = utcnow()
    async with db.session() as s:
        users = (
            await s.execute(
                select(User).where(User.id.in_(
                    select(Message.user_id).where(Message.created_at >= now - timedelta(hours=26)).distinct()
                ))
            )
        ).scalars().all()
    due = []
    for u in users:
        local = to_local(now, u.timezone)
        if local.hour == 3 and u.last_consolidated_on != local.strftime("%Y-%m-%d"):
            due.append(u.id)

    async def go(s, user):
        from .services import memory

        filled = await memory.backfill_embeddings(s, user)  # 配上向量服务以前记的，补算向量
        keyed = await memory.backfill_keywords(s, user)  # 还没有检索词的补上
        await s.commit()
        done = await consolidate.consolidate(s, user)
        if filled:
            done["embedded"] = filled
        if keyed:
            done["keywords"] = keyed
        user.last_consolidated_on = to_local(utcnow(), user.timezone).strftime("%Y-%m-%d")
        await s.commit()
        log.info("用户 %s 夜间整理：%s", user.id, done)

    _dispatch(_pick_ready(due, "consolidate", 10), go, "consolidate")


async def proactive_checks() -> None:
    from .services import briefing

    st = get_settings()
    now = utcnow()
    async with db.session() as s:
        active = set(
            (await s.execute(select(Message.user_id).where(Message.role == "user",
                                                           Message.created_at >= now - timedelta(days=3)).distinct()))
            .scalars().all()
        )
        users = (
            await s.execute(
                select(User).where(
                    User.proactive_enabled.is_(True),
                    # 3 天内说过话的；或者记了身边的人（只为提醒生日纪念日，见下面 go）
                    or_(User.id.in_(active), User.id.in_(select(Person.user_id).distinct())),
                )
            )
        ).scalars().all()
    due = []
    for u in users:
        if u.last_proactive_at and now - u.last_proactive_at < timedelta(hours=st.proactive_every_hours):
            continue
        if proactive.in_quiet(u):
            continue
        # 早报推送窗口内礼让早报，避免早上刚醒连发两条重复提醒
        if u.briefing_enabled and membership.is_member(u) and briefing.in_push_window(u):
            continue
        due.append(u.id)

    async def go(s, user):
        from .services import people, usage

        if await usage.over_limit(s, user, 0.8):
            return  # 用量快到上限，主动检查让位给用户自己的对话
        # 免费用户只提生日纪念日这类日子，完整的主动检查给会员
        only_people = user.id not in active or not membership.is_member(user)
        if only_people and not await people.signals(s, user):
            user.last_proactive_at = utcnow()  # 3 天没说话、也没有要提的日子：不打扰，3 小时后再看
            await s.commit()
            return
        outcome = await proactive.check(s, user, only_people=only_people)
        if outcome != "skipped":
            log.info("用户 %s 主动检查：%s", user.id, outcome)

    _dispatch(_pick_ready(due, "proactive", 20), go, "proactive")


async def tasks() -> None:
    st = get_settings()
    free = st.task_concurrency - len(_running_tasks)
    if free <= 0:
        return
    async with db.session() as s:
        ids = (
            await s.execute(select(Task.id).where(Task.status == "queued").order_by(Task.id).limit(free))
        ).scalars().all()
    for tid in ids:
        _running_tasks.add(tid)
        spawn(_run_task(tid), name=f"task:{tid}")


async def _run_task(task_id: int) -> None:
    try:
        async with db.session() as s:
            t = await s.get(Task, task_id)
            if t is None or t.status != "queued":
                return
            user = await s.get(User, t.user_id)
            from .services import usage

            if await usage.over_limit(s, user):
                t.status, t.finished_at, t.progress = "failed", utcnow(), "今天用量到上限了"
                t.result = "今天的用量到上限了，这件事明天再办。"
                await s.commit()
                return
            t.status, t.started_at, t.progress = "running", utcnow(), "开始了"
            await s.commit()
            from . import tracing

            try:
                async with tracing.trace("task", user.id, t.goal[:60]):
                    result = await runner.run_task(s, user, t)
            except Exception:  # noqa: BLE001
                log.exception("后台任务 %s 失败", task_id)
                await s.rollback()
                await s.refresh(t)
                if t.status == "cancelled":
                    return
                t.status, t.finished_at, t.progress = "failed", utcnow(), "出错了"
                t.result = "没办成：查资料时出错了，可能是搜索服务还没开通或网络不稳，可以稍后再让我试一次。"
                await s.commit()
                return
            await s.refresh(t)
            if t.status == "cancelled":
                return
            from .services import safety

            result, _ = await safety.sanitize_ai_output(user, result, fallback=safety.BLOCKED_OUTPUT, scene=2)
            t.status, t.result, t.finished_at, t.progress = "done", result[:6000], utcnow(), "办完了"
            # 结果存成一份文档：能在「功能 → 文档」里找回、导出 Word，之后也能接着改
            from .services import docs

            if result.strip():
                doc = await docs.create(s, user, t.goal.strip().splitlines()[0][:60], result, "report", source="task")
                t.doc_id = doc.id
            await s.commit()
            out = task_out(t, user.timezone)
            page = f"pages/doc/index?id={t.doc_id}" if t.doc_id else "pages/board/index"
            text = f"后台任务办完了：{t.goal[:40]}\n\n{result[:500]}"
            channel = await delivery.send_free(
                s, user, delivery.fit_oa(text, delivery.mp_link("在小程序里看完整结果", page)),
                page,
                {"title": delivery.mp_snippet(f"办完了：{t.goal}") or "后台任务办完了",
                 "time": f"{to_local(utcnow(), user.timezone):%Y年%m月%d日 %H:%M}",
                 "note": delivery.mp_snippet(result, title=t.goal) or delivery.mp_snippet(t.goal) or "点开查看结果"},
                kind="digest",
                actions=[{"type": "task_done", "task": out}], record_always=True,
            )
            if channel is None:
                from .services import inbox

                await inbox.put(s, user, f"后台任务「{t.goal[:40]}」办完了，结果存成了文档，在「功能 → 文档」里。")
            await s.commit()
    finally:
        _running_tasks.discard(task_id)
