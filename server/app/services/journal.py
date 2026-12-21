"""日记和晚间复盘。

- 每晚到复盘时间（默认 21:30，之后 2 小时内），服务号窗口开着、不在免打扰、今天还没写日记，就推一句因人而异的问话
  （根据今天办了什么、花了什么、走了多少步）。只用服务号窗口，不占小程序订阅额度（那是留给提醒的）。
- 用户在聊天里回答，它用 journal_save 记进当天的日记：心情 1–5、几句话、要点。
- 也可以在日记页自己写。一天一篇，聊天里再补充就接在后面。
"""

import logging
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Expense, JournalEntry, Message, Occurrence, User
from ..timeutil import WEEKDAY_CN, iso_local, local_to_utc, now_local, utcnow

log = logging.getLogger(__name__)

MOODS = {1: "很差", 2: "不太好", 3: "一般", 4: "不错", 5: "很好"}
MAX_TEXT = 4000
WINDOW = timedelta(hours=2)


def day_text(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.month}月{d.day}日 周{WEEKDAY_CN[d.weekday()]}"


def entry_out(e: JournalEntry, tz: str) -> dict:
    return {"id": e.id, "day": e.day, "day_text": day_text(e.day), "mood": e.mood, "text": e.text or "",
            "highlights": list(e.highlights or []), "source": e.source, "updated_at": iso_local(e.updated_at, tz)}


def today_str(user: User) -> str:
    return now_local(user.timezone).strftime("%Y-%m-%d")


async def get_day(s: AsyncSession, user: User, day: str) -> JournalEntry | None:
    return (await s.execute(select(JournalEntry).where(JournalEntry.user_id == user.id, JournalEntry.day == day))
            ).scalar_one_or_none()


def _mood(v) -> int | None:
    if v is None or v == "":
        return None
    try:
        m = int(v)
    except (TypeError, ValueError):
        raise ValueError("心情只能是 1 到 5") from None
    if not 1 <= m <= 5:
        raise ValueError("心情只能是 1 到 5")
    return m


async def save_from_chat(s: AsyncSession, user: User, *, text: str, mood=None, highlights=None,
                         day: str | None = None) -> tuple[JournalEntry, bool, dict | None]:
    """聊天里记：当天已有就接在后面。返回 (日记, 是否新建, 改之前的样子)。"""
    day = day or today_str(user)
    _check_day(user, day)
    e = await get_day(s, user, day)
    prev = None
    created = e is None
    if created:
        e = JournalEntry(user_id=user.id, day=day, text="", highlights=[], source="chat")
        s.add(e)
    else:
        prev = {"mood": e.mood, "text": e.text, "highlights": list(e.highlights or [])}
    text = (text or "").strip()
    if text and text not in (e.text or ""):
        e.text = ((e.text + "\n\n") if e.text else "") + text
        e.text = e.text[-MAX_TEXT:]
    m = _mood(mood)
    if m is not None:
        e.mood = m
    if highlights:
        merged = list(dict.fromkeys([*(e.highlights or []), *[str(h).strip()[:30] for h in highlights if str(h).strip()]]))
        e.highlights = merged[-5:]
    e.updated_at = utcnow()
    await s.flush()
    return e, created, prev


async def save_from_page(s: AsyncSession, user: User, day: str, *, text=None, mood="__keep__") -> JournalEntry:
    _check_day(user, day)
    e = await get_day(s, user, day)
    if e is None:
        e = JournalEntry(user_id=user.id, day=day, text="", highlights=[], source="page")
        s.add(e)
    if text is not None:
        e.text = str(text)[:MAX_TEXT]
    if mood != "__keep__":
        e.mood = _mood(mood)
    e.updated_at = utcnow()
    await s.flush()
    return e


def _check_day(user: User, day: str) -> None:
    try:
        d = date.fromisoformat(day)
    except ValueError:
        raise ValueError("日期格式是 YYYY-MM-DD") from None
    today = now_local(user.timezone).date()
    if d > today or d < today - timedelta(days=7):
        raise ValueError("只能写今天和过去 7 天的日记")


async def list_entries(s: AsyncSession, user: User, before: str | None, limit: int) -> tuple[list[JournalEntry], bool]:
    q = select(JournalEntry).where(JournalEntry.user_id == user.id)
    if before:
        q = q.where(JournalEntry.day < before)
    rows = (await s.execute(q.order_by(JournalEntry.day.desc()).limit(limit + 1))).scalars().all()
    return list(rows[:limit]), len(rows) > limit


async def moods(s: AsyncSession, user: User, start: str, end: str) -> dict[str, JournalEntry]:
    rows = (await s.execute(select(JournalEntry).where(
        JournalEntry.user_id == user.id, JournalEntry.day >= start, JournalEntry.day <= end))).scalars().all()
    return {e.day: e for e in rows}


# ---------- 晚间复盘 ----------


def _active_window_day(user: User) -> str | None:
    """若当前处于晚间复盘 2 小时窗口内（支持 22:01 及之后跨午夜），返回该轮所属的当地日期。"""
    local = now_local(user.timezone)
    hh, mm = (int(x) for x in (user.reflection_time or "21:30").split(":"))
    start_today = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    for start in (start_today, start_today - timedelta(days=1)):
        if start <= local < start + WINDOW:
            return start.strftime("%Y-%m-%d")
    return None


def due(user: User) -> bool:
    """到复盘时间了没有（之后 2 小时内，支持跨午夜），这一轮问过没有。"""
    if not user.reflection_enabled:
        return False
    win_day = _active_window_day(user)
    if win_day is None:
        return False
    return user.last_reflection_on != win_day


async def _facts(s: AsyncSession, user: User) -> list[str]:
    from . import werun

    tz = user.timezone
    start = now_local(tz).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    a, b = local_to_utc(start, tz), local_to_utc(start + timedelta(days=1), tz)
    facts = []
    from ..models import Reminder

    done = (await s.execute(select(Reminder.title).join(Occurrence, Occurrence.reminder_id == Reminder.id).where(
        Occurrence.user_id == user.id, Occurrence.status == "confirmed", Occurrence.confirmed_at >= a,
        Occurrence.confirmed_at < b).limit(5))).scalars().all()
    if done:
        facts.append("今天办完的提醒：" + "、".join(done))
    total = (await s.execute(select(func.sum(Expense.amount_cents)).where(
        Expense.user_id == user.id, Expense.spent_at >= a, Expense.spent_at < b))).scalar()
    if total:
        facts.append(f"今天记的花销一共 {total / 100:g} 元")
    if user.werun:
        today = (await werun.days(s, user, start.date().isoformat(), start.date().isoformat())).get(start.date().isoformat())
        if today:
            facts.append(f"今天走了 {today} 步" + (f"（目标 {user.step_goal}）" if user.step_goal else ""))
    return facts


async def ask(s: AsyncSession, user: User) -> bool:
    """晚间小结：今天做完几件、还剩什么、接下来几天、快到的截止、要不要挪，最后问一句今天过得怎么样（见 services/evening）。
    今天已经写过日记就不问心情，只发小结；什么事都没有就只问心情。发出去了返回 True。无论发没发，本轮都不再发。"""
    from ..models import Proposal
    from ..reminders import delivery
    from ..schemas import agent_name_of
    from . import evening, proposals

    ref_day = _active_window_day(user) or today_str(user)
    user.last_reflection_on = ref_day
    await s.commit()
    if not await delivery.oa_allowed(s, user, "digest"):
        return False  # 服务号名额要留给后面的到点提醒；也不占小程序额度
    e = await get_day(s, user, today_str(user))
    wrote = e is not None and bool(e.text or e.mood)
    text, raw_actions = await evening.compose(
        s, user, ask=not wrote, facts=await _facts(s, user), name=agent_name_of(user), create_proposal=False
    )
    if not text:
        return False
    from . import safety

    text, replaced = await safety.sanitize_ai_output(user, text, fallback="今天过得怎么样？有空聊聊。", scene=2)
    if replaced:
        raw_actions = []
    suffix = ("\n" + delivery.mp_link("写日记", "pages/journal/index")) if not wrote else ""
    out = delivery.fit_oa(text, delivery.mp_link("在小程序里看", "pages/board/index"), suffix=suffix)
    ok = await delivery.send_oa(s, user, delivery.keep_alive_note(user, out))
    if ok:
        actions: list[dict] = []
        for a in raw_actions:
            if a.get("type") == "_proposal_spec":
                p = Proposal(user_id=user.id, summary=a["summary"], items=a["items"])
                s.add(p)
                await s.flush()
                actions.append({"type": "proposal_created", "proposal": proposals.proposal_out(p, user.timezone)})
            else:
                actions.append(a)
        if not wrote:
            user.reflection_sent_on = today_str(user)  # 接下来用户说的今天的事记进日记
        s.add(Message(user_id=user.id, role="assistant", text=text, channel="push", actions=actions or None))
    # 发送失败时 send_oa 可能已标记 oa_window_sent=WINDOW_MAX / oa_subscribed=False，直接 commit 保留且无孤儿 Proposal
    await s.commit()
    return ok


async def asked_tonight(s: AsyncSession, user: User) -> bool:
    """今晚真的问出去了、还没记日记：系统提示里提醒模型把用户接下来说的记进日记。"""
    if user.reflection_sent_on != today_str(user):
        return False
    e = await get_day(s, user, today_str(user))
    return e is None or not (e.text or e.mood)
