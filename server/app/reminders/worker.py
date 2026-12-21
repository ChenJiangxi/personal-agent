"""定时引擎：每隔几秒扫一遍。

1. 到点的提醒规则 → 生成一条 pending 的 Occurrence，并算出下一次触发时间
2. 到点的 pending Occurrence → 发出（kind=agent 时先生成内容）
3. 发出后没确认的 → 按用户设置追问，追问次数用完就记为 missed

单实例运行；多实例部署时要给第 1、2 步加数据库行锁，否则会重复发。
"""

import asyncio
import logging
import time
from datetime import timedelta

from sqlalchemy import select, update

from .. import db, media
from ..agent import runner
from ..config import get_settings
from ..locks import spawn, user_lock
from ..models import Occurrence, Reminder, User
from ..timeutil import utcnow
from ..services import invites, records
from . import delivery
from .schedule import next_fire

log = logging.getLogger(__name__)

STALE_AFTER = timedelta(hours=6)  # 服务停机太久，过期太久的提醒不再补发
MAX_FAILURES = 3  # 同一次提醒处理出错几次后不再重试（记成未送达），免得每 15 秒重发一遍
RETRY_GAP = 60.0  # 出错后至少隔这么多秒再试
_failures: dict[int, tuple[int, float]] = {}  # occ_id → (出错次数, 上次出错的时间)，单进程，放内存里
BATCH = 200


CLEANUP_EVERY = 6 * 3600


last_tick_at = 0.0  # 上一轮跑完的时间（time.time()），健康检查用它判断提醒引擎还在不在转


async def run(stop: asyncio.Event) -> None:
    global last_tick_at
    last_tick_at = time.time()  # 第一轮跑完之前健康检查也算正常
    interval = get_settings().worker_interval_sec
    log.info("提醒引擎启动，间隔 %s 秒", interval)
    last_cleanup = 0.0
    while not stop.is_set():
        try:
            await tick()
        except Exception:  # noqa: BLE001
            log.exception("提醒引擎这一轮出错")
        last_tick_at = time.time()
        if time.time() - last_cleanup > CLEANUP_EVERY:
            last_cleanup = time.time()
            try:
                total = 0
                for _ in range(20):  # 一次删 500 个，最多连删 20 批，上传多时也追得上
                    async with db.session() as s:
                        n = await media.cleanup(s)
                    total += n
                    if n < 500:
                        break
                if total:
                    log.info("删掉了 %s 个过期的上传原文件", total)
            except Exception:  # noqa: BLE001
                log.exception("清理上传文件出错")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass


async def tick() -> None:
    try:
        await send_heads_up()  # 可选功能：出错只记日志，正点提醒照常
    except Exception:  # noqa: BLE001
        log.exception("开始前提醒这一轮出错")
    await materialize_due()
    await deliver_pending()
    await nag_unconfirmed()


LEAD_MAX = timedelta(minutes=180)


async def send_heads_up() -> None:
    """开始前先叫一次：到了「下次时间 - 提前量」、还没到正点、这一次还没叫过。"""
    now = utcnow()
    async with db.session() as s:
        rows = (
            await s.execute(
                select(Reminder)
                .where(Reminder.status == "active", Reminder.lead_min > 0,
                       Reminder.next_fire_at > now, Reminder.next_fire_at <= now + LEAD_MAX)
                .order_by(Reminder.next_fire_at)
                .limit(BATCH)
            )
        ).scalars().all()
        due = [r.id for r in rows
               if r.lead_sent_for != r.next_fire_at and r.next_fire_at - timedelta(minutes=r.lead_min) <= now]
    for rid in due:
        await _heads_up_one(rid)


async def _heads_up_one(rid: int) -> None:
    async with db.session() as s:
        r = await s.get(Reminder, rid)
        if r is None:
            return
        lock = user_lock(r.user_id)
        if lock.locked():
            return  # 用户正在对话，下一轮再发
        async with lock:
            await s.refresh(r)
            now = utcnow()
            if r.status != "active" or not r.next_fire_at or r.next_fire_at <= now or r.lead_sent_for == r.next_fire_at:
                return
            # 先记下「这一次叫过了」并落库释放写锁：提前那声只试一次，出错也不重试，也不在 HTTP 期间锁库
            r.lead_sent_for = r.next_fire_at
            await s.commit()
            user = await s.get(User, r.user_id)
            try:
                await delivery.send_heads_up(s, user, r)
            except Exception:  # noqa: BLE001
                log.exception("提前提醒发送出错 reminder=%s", rid)
                await s.rollback()
                return
            await s.commit()


async def materialize_due() -> None:
    now = utcnow()
    async with db.session() as s:
        due = (
            await s.execute(
                select(Reminder)
                .where(Reminder.status == "active", Reminder.next_fire_at <= now)
                .order_by(Reminder.next_fire_at)
                .limit(BATCH)
            )
        ).scalars().all()
        for r in due:
            # 上一次还没确认的，新的一次到了就算错过
            await s.execute(
                update(Occurrence)
                .where(Occurrence.reminder_id == r.id, Occurrence.status == "sent")
                .values(status="missed", next_nag_at=None)
            )
            s.add(Occurrence(reminder_id=r.id, user_id=r.user_id, scheduled_at=r.next_fire_at, status="pending"))
            if r.repeat:
                # 从现在往后算，停机期间错过的那几次不补
                r.next_fire_at = next_fire(r.repeat, r.timezone, max(now, r.next_fire_at))
            else:
                r.next_fire_at = None
                r.status = "finished"
        await s.commit()


# 要先调模型才能发的提醒（盯着、到点替你查内容、跟进）放到后台跑，最多 MODEL_CONCURRENCY 个同时；
# 普通提醒照常在这一轮里马上发，不排在它们后面等模型
MODEL_KINDS = ("watch", "agent", "followup")
MODEL_CONCURRENCY = 3
_model_sem: asyncio.Semaphore | None = None
_model_inflight: set[int] = set()


async def deliver_pending() -> None:
    now = utcnow()
    async with db.session() as s:
        rows = (
            await s.execute(
                select(Occurrence.id, Reminder.kind)
                .join(Reminder, Reminder.id == Occurrence.reminder_id)
                .where(Occurrence.status == "pending", Occurrence.scheduled_at <= now)
                .order_by(Occurrence.scheduled_at)
                .limit(BATCH)
            )
        ).all()
    for occ_id, kind in rows:
        if kind in MODEL_KINDS:
            _spawn_model(occ_id)
        else:
            await _deliver_one(occ_id, nag=False)


def _spawn_model(occ_id: int) -> None:
    global _model_sem
    if occ_id in _model_inflight:
        return
    if _model_sem is None:
        _model_sem = asyncio.Semaphore(MODEL_CONCURRENCY)
    _model_inflight.add(occ_id)

    async def go():
        try:
            async with _model_sem:
                await _deliver_one(occ_id, nag=False)
        finally:
            _model_inflight.discard(occ_id)

    spawn(go(), name=f"remind-model:{occ_id}")


async def nag_unconfirmed() -> None:
    now = utcnow()
    async with db.session() as s:
        ids = (
            await s.execute(
                select(Occurrence.id)
                .where(Occurrence.status == "sent", Occurrence.next_nag_at <= now)
                .order_by(Occurrence.next_nag_at)
                .limit(BATCH)
            )
        ).scalars().all()
    for occ_id in ids:
        await _deliver_one(occ_id, nag=True)


async def _deliver_one(occ_id: int, *, nag: bool) -> None:
    fails, last = _failures.get(occ_id, (0, 0.0))
    if fails and time.monotonic() - last < RETRY_GAP:
        return
    async with db.session() as s:
        occ = await s.get(Occurrence, occ_id)
        if occ is None:
            return
        lock = user_lock(occ.user_id)
        if lock.locked():
            return  # 这个用户正在对话，下一轮再发，别让一个人卡住所有人
        async with lock:
            await s.refresh(occ)
            expected = "sent" if nag else "pending"
            if occ.status != expected:
                return  # 等锁期间被用户确认或改动了
            user = await s.get(User, occ.user_id)
            r = await s.get(Reminder, occ.reminder_id)
            now = utcnow()
            try:
                if nag:
                    await _nag(s, user, r, occ, now)
                else:
                    await _first(s, user, r, occ, now)
                await s.commit()
                _failures.pop(occ_id, None)
            except Exception:  # noqa: BLE001
                log.exception("发送提醒 occ=%s 出错", occ_id)
                await s.rollback()
                fails += 1
                _failures[occ_id] = (fails, time.monotonic())
                if fails >= MAX_FAILURES:
                    # 连着出错：不再重试。首次提醒记成未送达（页面上看得到），追问就停在这里
                    _failures.pop(occ_id, None)
                    await s.refresh(occ)
                    if occ.status == expected:
                        if nag:
                            occ.next_nag_at = None
                        else:
                            occ.status = "undelivered"
                        await s.commit()


async def _first(s, user: User, r: Reminder | None, occ: Occurrence, now) -> None:
    if r is None or r.status == "cancelled":
        occ.status = "cancelled"
        occ.next_nag_at = None
        return
    if now - occ.scheduled_at > STALE_AFTER:
        occ.status = "missed"
        return
    if r.kind == "watch":
        await _watch(s, user, r, occ, now)
        return
    if r.kind == "habit" and r.habit_id and await records.checked_today(s, user, r.habit_id):
        occ.status = "done"  # 今天已经打过卡，不用再问
        return
    if r.kind == "followup":
        if not user.followups_enabled:
            occ.status = "done"
            return
        from ..agent.proactive import in_quiet, quiet_end_utc

        if in_quiet(user):
            occ.scheduled_at = quiet_end_utc(user)  # 免打扰时段顺延到早上
            return
        from ..services import membership

        prefix = f"{user.user_title}，" if user.user_title else ""
        if not membership.is_member(user):
            occ.content = f"{prefix}上次说的「{r.title}」，怎么样了？"  # 免费用户不花模型，用固定的一句
        else:
            try:
                occ.content = await runner.generate_push(
                    s, user,
                    f"到了约好跟进的时间。要跟进的事：{r.title}。背景和想问的：{r.prompt or '无'}。"
                    "像朋友一样自然地问一句，不重复原话，不超过 60 字。",
                )
            except Exception:  # noqa: BLE001
                log.exception("生成跟进问题失败 reminder=%s", r.id)
                occ.content = f"{prefix}上次说的「{r.title}」，怎么样了？"
    if r.kind == "agent" and not occ.content:
        from ..services import membership

        if not membership.is_member(user):
            # 会员到期后留下的定时内容提醒：不再生成内容，只按标题提醒
            occ.content = f"{r.title}（到点替你查好内容是会员功能，续费后恢复）"
        else:
            try:
                occ.content = await runner.generate_push(s, user, r.prompt or r.title)
            except Exception:  # noqa: BLE001
                log.exception("生成定时内容失败 reminder=%s", r.id)
                occ.content = f"{r.title}（这次内容没生成出来）"
    if r.kind in ("agent", "followup") and occ.content:
        from ..services import safety

        occ.content, _ = await safety.sanitize_ai_output(
            user, occ.content, fallback=f"提醒你：{r.title}", scene=2
        )
        await s.commit()  # 生成好的内容先存下：发送出错重试时不再调一次模型
    channel = await delivery.deliver(s, user, r, occ, nag=False)
    if channel is None:
        occ.status = "undelivered"
        log.info("提醒未送达 occ=%s user=%s：服务号窗口已关且没有订阅额度", occ.id, user.id)
        return
    occ.sent_at = now
    occ.last_channel = channel
    if r.require_confirm:
        occ.status = "sent"
        occ.next_nag_at = now + timedelta(minutes=user.nag_interval_min)
    else:
        occ.status = "done"


async def _nag(s, user: User, r: Reminder | None, occ: Occurrence, now) -> None:
    if r is None or r.status == "cancelled":
        occ.status = "cancelled"
        occ.next_nag_at = None
        return
    if now - occ.scheduled_at > STALE_AFTER:
        occ.status = "missed"
        occ.next_nag_at = None
        return
    if occ.nag_count >= user.nag_max:
        occ.status = "missed"
        occ.next_nag_at = None
        if r.watcher_user_id:
            await invites.notify_watcher(s, r, occ, "missed")
        return
    channel = await delivery.deliver(s, user, r, occ, nag=True)
    occ.nag_count += 1
    occ.next_nag_at = now + timedelta(minutes=user.nag_interval_min)
    if channel:
        occ.last_channel = channel


async def _watch(s, user: User, r: Reminder, occ: Occurrence, now) -> None:
    """帮你盯着：查一次；有变化才发，没变化只更新记录。免打扰时查到的变化顺延到早上再发。"""
    from ..agent.proactive import in_quiet, quiet_end_utc

    if occ.content:  # 之前查到变化、因免打扰顺延的
        channel = await delivery.deliver(s, user, r, occ, nag=False)
        occ.status = "done" if channel else "undelivered"
        occ.sent_at, occ.last_channel = (now, channel) if channel else (None, None)
        return
    if r.ends_at and now > r.ends_at:
        r.status, r.next_fire_at = "finished", None
        occ.status = "done"
        return
    if in_quiet(user):
        occ.status = "done"  # 免打扰时段不查，省一次模型调用；早上的那次会接着查
        return
    from ..services import membership

    if not membership.is_member(user):
        occ.status = "done"  # 盯着只给会员；到期后不查，续费后接着查
        return
    try:
        notify, text = await runner.check_watch(s, user, r.title, r.prompt, r.watch_state)
    except Exception:  # noqa: BLE001
        log.exception("盯着的事检查失败 reminder=%s", r.id)
        occ.status = "done"
        return
    r.watch_checked_at = now
    if not notify:
        occ.content = text
        r.watch_state = text[:500]
        occ.status = "done"  # 没变化，不打扰
        return
    from ..services import safety

    text, _ = await safety.sanitize_ai_output(user, text, fallback=f"盯着的「{r.title}」有变化，打开小程序查看。", scene=2)
    occ.content = text
    r.watch_state = f"已通知：{text}"[:500]
    if r.stop_after_notify:
        r.status, r.next_fire_at = "finished", None
    if in_quiet(user):
        occ.scheduled_at = quiet_end_utc(user)  # 内容已存进 occ.content，早上发
        return
    await s.commit()  # 先把检查结果落库，避免推送网络调用期间占着写锁
    channel = await delivery.deliver(s, user, r, occ, nag=False)
    occ.status = "done" if channel else "undelivered"
    occ.sent_at, occ.last_channel = (now, channel) if channel else (None, None)
