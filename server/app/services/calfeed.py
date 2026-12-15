"""订阅日历：给每个用户一个带密钥的 .ics 链接，手机日历订阅后自动同步提醒、生日纪念日、目标步骤和账单。"""

import calendar as pycal
import secrets
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Goal, GoalStep, JournalEntry, ListItem, Occurrence, Person, Reminder, User
from ..reminders.schedule import next_fire
from ..schemas import agent_name_of
from ..timeutil import UTC, now_local, to_local, tzinfo, utcnow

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


def _lunar_month_map(year: int, month: int, last_day_num: int) -> dict[str, dict]:
    """返回该月每天的农历短字、节气/传统节日，供小程序月历格显示。"""
    out: dict[str, dict] = {}
    try:
        from lunar_python import Solar
    except Exception:  # noqa: BLE001
        return out
    keep_solar = {"元旦节": "元旦", "劳动节": "劳动节", "国庆节": "国庆", "儿童节": "儿童节", "教师节": "教师节"}
    keep_lunar = {"春节", "元宵节", "端午节", "七夕节", "中秋节", "重阳节", "腊八节", "除夕"}
    for d in range(1, last_day_num + 1):
        key = f"{year:04d}-{month:02d}-{d:02d}"
        try:
            solar = Solar.fromYmd(year, month, d)
            lunar = solar.getLunar()
            jieqi = lunar.getJieQi() or ""
            l_fest = next((f for f in (lunar.getFestivals() or []) if f in keep_lunar), "")
            s_fest = next((keep_solar[f] for f in (solar.getFestivals() or []) if f in keep_solar), "")
            m_name = lunar.getMonthInChinese() + "月"
            d_name = lunar.getDayInChinese()
            full = f"农历{m_name}{d_name}"
            if l_fest:
                short, special = l_fest.replace("节", "") if len(l_fest) > 2 else l_fest, True
            elif s_fest:
                short, special = s_fest, True
            elif jieqi:
                short, special = jieqi, True
            elif lunar.getDay() == 1:
                short, special = m_name, False
            else:
                short, special = d_name, False
            out[key] = {"short": short, "full": full, "special": special}
        except Exception:  # noqa: BLE001
            continue
    return out


_KIND_ORDER = {"date": 0, "bill": 1, "remind": 2, "todo": 3, "goal": 4, "journal": 5}


async def month_view(s: AsyncSession, user: User, year: int | None = None, month: int | None = None) -> dict:
    """聚合指定公历月份的全部日程：提醒、待办、目标截止、生日纪念日、固定账单与日记。"""
    from . import money, people

    tz_name = user.timezone or "Asia/Shanghai"
    tz = tzinfo(tz_name)
    today_dt = now_local(tz_name).date()
    y = int(year) if year is not None else today_dt.year
    m = int(month) if month is not None else today_dt.month
    if not (1970 <= y <= 2100 and 1 <= m <= 12):
        raise ValueError("年份或月份超出范围")

    last_num = pycal.monthrange(y, m)[1]
    first_day = date(y, m, 1)
    last_day = date(y, m, last_num)
    first_s, last_s = first_day.isoformat(), last_day.isoformat()
    start_utc = datetime(y, m, 1, 0, 0, tzinfo=tz).astimezone(UTC).replace(tzinfo=None)
    end_utc = (datetime(y, m, last_num, 0, 0, tzinfo=tz) + timedelta(days=1)).astimezone(UTC).replace(tzinfo=None)

    days: dict[str, list[dict]] = {}

    def push(day_s: str, item: dict) -> None:
        if first_s <= day_s <= last_s:
            days.setdefault(day_s, []).append(item)

    # 1. 提醒：本月已有触发记录 + 活跃提醒规则展开
    seen_rem: set[tuple[int, str, str]] = set()
    occs = (
        await s.execute(
            select(Occurrence, Reminder)
            .join(Reminder, Reminder.id == Occurrence.reminder_id)
            .where(Occurrence.user_id == user.id, Occurrence.scheduled_at >= start_utc, Occurrence.scheduled_at < end_utc)
            .order_by(Occurrence.scheduled_at)
        )
    ).all()
    for occ, rem in occs:
        loc = to_local(occ.scheduled_at, tz_name)
        day_s, hm = loc.date().isoformat(), loc.strftime("%H:%M")
        seen_rem.add((rem.id, day_s, hm))
        push(day_s, {
            "id": f"occ-{occ.id}",
            "kind": "remind",
            "title": rem.title,
            "time": hm,
            "sub": rem.note or "",
            "status": occ.status,
            "done": occ.status in ("confirmed", "done"),
            "url": f"/pages/occurrence/index?id={occ.id}",
        })

    rems = (
        await s.execute(
            select(Reminder).where(
                Reminder.user_id == user.id,
                Reminder.status == "active",
                Reminder.kind.in_(("notify", "habit", "followup", "agent")),
                Reminder.next_fire_at.is_not(None),
                Reminder.next_fire_at < end_utc,
            )
        )
    ).scalars().all()
    for rem in rems:
        t, steps_n = rem.next_fire_at, 0
        while t and t < end_utc and steps_n < 40:
            if t >= start_utc:
                loc = to_local(t, tz_name)
                day_s, hm = loc.date().isoformat(), loc.strftime("%H:%M")
                if (rem.id, day_s, hm) not in seen_rem:
                    seen_rem.add((rem.id, day_s, hm))
                    push(day_s, {
                        "id": f"rem-{rem.id}-{day_s}-{hm}",
                        "kind": "remind",
                        "title": rem.title,
                        "time": hm,
                        "sub": rem.note or "",
                        "status": "scheduled",
                        "done": False,
                        "url": "",
                    })
            steps_n += 1
            t = next_fire(rem.repeat, rem.timezone, t) if rem.repeat else None

    # 2. 排了日期的清单待办
    todos = (
        await s.execute(
            select(ListItem).where(
                ListItem.user_id == user.id,
                ListItem.due.is_not(None),
                ListItem.due >= first_s,
                ListItem.due <= last_s,
            ).order_by(ListItem.due, ListItem.done, ListItem.id)
        )
    ).scalars().all()
    for it in todos:
        push(it.due, {
            "id": f"todo-{it.id}",
            "kind": "todo",
            "todo_id": it.id,
            "title": it.content,
            "sub": it.list_name or "清单",
            "done": bool(it.done),
            "url": "/pages/records/index?tab=lists",
        })

    # 3. 目标步骤截止日
    steps = (
        await s.execute(
            select(GoalStep, Goal)
            .join(Goal, Goal.id == GoalStep.goal_id)
            .where(
                GoalStep.user_id == user.id,
                Goal.status == "active",
                GoalStep.due.is_not(None),
                GoalStep.due >= first_s,
                GoalStep.due <= last_s,
            ).order_by(GoalStep.due, GoalStep.position)
        )
    ).all()
    for st, g in steps:
        push(st.due, {
            "id": f"step-{st.id}",
            "kind": "goal",
            "title": st.title,
            "sub": g.title,
            "done": bool(st.done),
            "url": f"/pages/goal/index?id={g.id}",
        })

    # 4. 身边的人：生日与纪念日（支持公历与农历按目标年份换算）
    ps = (await s.execute(select(Person).where(Person.user_id == user.id))).scalars().all()
    for p in ps:
        for item in (p.dates or []):
            try:
                _, mo, d = people.parse_date(item.get("date"))
            except ValueError:
                continue
            label = item.get("label") or "纪念日"
            if item.get("lunar"):
                for ly in (y - 1, y, y + 1):
                    sd = people._solar_of_lunar(ly, mo, d)
                    if sd and sd.year == y and sd.month == m:
                        push(sd.isoformat(), {
                            "id": f"person-{p.id}-{label}-{sd.isoformat()}",
                            "kind": "date",
                            "title": f"{p.name} · {label}",
                            "sub": people.lunar_text(mo, d),
                            "url": f"/pages/person/index?id={p.id}",
                        })
            elif mo == m:
                day_c = min(d, last_num)
                day_s = date(y, m, day_c).isoformat()
                push(day_s, {
                    "id": f"person-{p.id}-{label}-{day_s}",
                    "kind": "date",
                    "title": f"{p.name} · {label}",
                    "sub": f"{mo}月{d}日",
                    "url": f"/pages/person/index?id={p.id}",
                })

    # 5. 固定账单（本月到期 + 月度循环账单在未来月份投影）
    for b in await money.bills(s, user):
        if not b.next_due:
            continue
        try:
            due_d = date.fromisoformat(b.next_due)
        except ValueError:
            continue
        amt = f"¥{b.amount_cents / 100:g}"
        if first_day <= due_d <= last_day:
            push(due_d.isoformat(), {
                "id": f"bill-{b.id}-{due_d.isoformat()}",
                "kind": "bill",
                "title": b.name,
                "sub": f"固定支出 {amt}",
                "url": "/pages/money/index",
            })
        elif b.cycle == "monthly" and first_day > due_d:
            proj = date(y, m, min(due_d.day, last_num)).isoformat()
            push(proj, {
                "id": f"bill-{b.id}-{proj}",
                "kind": "bill",
                "title": b.name,
                "sub": f"预计固定支出 {amt}",
                "url": "/pages/money/index",
            })

    # 6. 日记
    journals = (
        await s.execute(
            select(JournalEntry).where(
                JournalEntry.user_id == user.id,
                JournalEntry.day >= first_s,
                JournalEntry.day <= last_s,
            )
        )
    ).scalars().all()
    for j in journals:
        snippet = (j.text or "").strip().replace("\n", " ")
        push(j.day, {
            "id": f"journal-{j.id}",
            "kind": "journal",
            "title": "当日日记",
            "sub": snippet[:52] + ("…" if len(snippet) > 52 else ""),
            "mood": j.mood,
            "url": "/pages/journal/index",
        })

    for day_s, items in days.items():
        items.sort(key=lambda x: (_KIND_ORDER.get(x["kind"], 9), x.get("time") or "", 1 if x.get("done") else 0))

    return {
        "year": y,
        "month": m,
        "today": today_dt.isoformat(),
        "lunar": _lunar_month_map(y, m, last_num),
        "days": days,
        "calendar_sync": urls(user),
    }
