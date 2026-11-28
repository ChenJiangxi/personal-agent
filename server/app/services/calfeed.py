"""订阅日历：给每个用户一个带密钥的 .ics 链接，手机日历订阅后自动同步提醒、生日纪念日、目标步骤和账单。"""

import secrets
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Goal, GoalStep, Reminder, User
from ..reminders.schedule import next_fire
from ..schemas import agent_name_of
from ..timeutil import utcnow

WINDOW_DAYS = 60
MAX_EVENTS = 400


def urls(user: User) -> dict:
    if not user.calendar_token:
        return {"enabled": False, "url": None, "webcal": None}
    base = (get_settings().public_base_url or "").rstrip("/")
    url = f"{base}/cal/{user.calendar_token}.ics"
    return {"enabled": True, "url": url, "webcal": "webcal://" + url.split("://", 1)[-1]}


def new_token(user: User) -> None:
    user.calendar_token = secrets.token_urlsafe(24)[:32]


def _esc(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """按 RFC 5545，每行不超过 75 字节，续行以空格开头（中文按 UTF-8 字节数算）。"""
    out, cur = [], b""
    for ch in line:
        b = ch.encode()
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode())
            cur = b""
        cur += b
    out.append(cur.decode())
    return "\r\n ".join(out)


def _utc(dt: datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%SZ")


def _event(uid: str, summary: str, *, start: datetime | None = None, day: date | None = None,
           desc: str = "", alarm: bool = True) -> list[str]:
    lines = ["BEGIN:VEVENT", f"UID:{uid}@personal-agent", f"DTSTAMP:{_utc(utcnow())}", f"SUMMARY:{_esc(summary)}"]
    if start is not None:
        lines += [f"DTSTART:{_utc(start)}", "DURATION:PT15M"]
    else:
        lines += [f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + timedelta(days=1):%Y%m%d}"]
    if desc:
        lines.append(f"DESCRIPTION:{_esc(desc)}")
    if alarm and start is not None:
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(summary)}", "TRIGGER:PT0M", "END:VALARM"]
    lines.append("END:VEVENT")
    return lines


async def build(s: AsyncSession, user: User) -> str:
    from . import money, people

    now = utcnow()
    end = now + timedelta(days=WINDOW_DAYS)
    events: list[list[str]] = []
    rows = (
        await s.execute(select(Reminder).where(Reminder.user_id == user.id, Reminder.status == "active",
                                               Reminder.kind.in_(("notify", "habit", "followup")),
                                               Reminder.next_fire_at.is_not(None)))
    ).scalars().all()
    for p, o in await people.upcoming(s, user, within_days=365, limit=100):
        d = date.fromisoformat(o["next"])
        lunar = f"（{o['date_text']}）" if o["lunar"] else ""
        events.append(_event(f"p{p.id}-{o['label']}-{o['next']}", f"{p.name}{o['label']}{lunar}", day=d, alarm=False))
    steps = (
        await s.execute(select(GoalStep, Goal).join(Goal, Goal.id == GoalStep.goal_id)
                        .where(GoalStep.user_id == user.id, GoalStep.done.is_(False), GoalStep.due.is_not(None),
                               Goal.status == "active"))
    ).all()
    for st, g in steps:
        events.append(_event(f"s{st.id}", f"{g.title}：{st.title}", day=date.fromisoformat(st.due), alarm=False))
    for b in await money.bills(s, user):
        events.append(_event(f"bill{b.id}-{b.next_due}", f"{b.name} {b.amount_cents / 100:g} 元",
                             day=date.fromisoformat(b.next_due), alarm=False))
    # 提醒放在最后：每日习惯一多，展开出来的事件会把生日、账单挤出上限
    for r in rows:
        t, n = r.next_fire_at, 0
        while t and t < end and n < 14 and len(events) < MAX_EVENTS:
            events.append(_event(f"r{r.id}-{_utc(t)}", r.title, start=t, desc=r.note or ""))
            n += 1
            t = next_fire(r.repeat, r.timezone, t) if r.repeat else None
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//personal-agent//CN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_esc(agent_name_of(user))}", f"X-WR-TIMEZONE:{user.timezone}",
             "REFRESH-INTERVAL;VALUE=DURATION:PT1H", "X-PUBLISHED-TTL:PT1H"]
    for ev in events[:MAX_EVENTS]:
        lines += ev
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"
