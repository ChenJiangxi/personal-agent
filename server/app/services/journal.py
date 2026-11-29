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

ASK_PROMPT = """你是用户的私人助理「{name}」。现在是晚上，问用户一句今天过得怎么样，像熟人发微信：一句话、30 字以内，
挑下面今天的一件具体的事带上（比如办完的事、走的步数、花的钱），别罗列，别说教，不加表情；什么都没有就简单问一句。

今天的情况：
{facts}
"""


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


def due(user: User) -> bool:
    """到复盘时间了没有（之后 2 小时内），今天问过没有。"""
    if not user.reflection_enabled:
        return False
    local = now_local(user.timezone)
    if user.last_reflection_on == local.strftime("%Y-%m-%d"):
        return False
    hh, mm = (int(x) for x in (user.reflection_time or "21:30").split(":"))
    start = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return start <= local < start + WINDOW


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
    """推一句复盘问话。发出去了返回 True。无论发没发，今天都不再问。"""
    from ..agent import llm
    from ..reminders import delivery
    from ..schemas import agent_name_of
    from . import usage

    user.last_reflection_on = today_str(user)
    await s.commit()
    e = await get_day(s, user, today_str(user))
    if e is not None and (e.text or e.mood):
        return False  # 今天已经写过了
    if delivery.window_left(user) < 2:
        return False  # 服务号窗口快关了，不占小程序额度
    facts = await _facts(s, user)
    text = "今天过得怎么样？随便说两句，我帮你记进日记。"
    if not await usage.over_limit(s, user, 0.9):
        try:
            got = (await llm.complete([{"role": "user", "content": ASK_PROMPT.format(
                name=agent_name_of(user), facts="\n".join(f"- {f}" for f in facts) or "- （没什么记录）")}],
                model=llm.cheap_model()) or "").strip()
            await usage.add(s, user, 1)
            if 4 <= len(got) <= 80:
                text = got
        except Exception as ex:  # noqa: BLE001  模型出错就用默认的问法
            log.warning("用户 %s 复盘问话没写成：%s", user.id, ex.__class__.__name__)
    # 问话很短，fit_oa 只在超长时才附链接，所以直接接上
    ok = await delivery.send_oa(s, user, text + "\n" + delivery.mp_link("写日记", "pages/journal/index"))
    if ok:
        user.reflection_sent_on = today_str(user)
        s.add(Message(user_id=user.id, role="assistant", text=text, channel="push"))
    await s.commit()
    return ok


async def asked_tonight(s: AsyncSession, user: User) -> bool:
    """今晚真的问出去了、还没记日记：系统提示里提醒模型把用户接下来说的记进日记。"""
    if user.reflection_sent_on != today_str(user):
        return False
    e = await get_day(s, user, today_str(user))
    return e is None or not (e.text or e.mood)
