"""清单、记账、习惯。模型工具和小程序接口共用这里的逻辑。"""

from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Expense, Habit, HabitCheckin, ListItem, Reminder, User
from ..reminders.schedule import next_fire
from ..timeutil import iso_local, local_to_utc, now_local, tzinfo, utcnow

CATEGORIES = ["餐饮", "交通", "购物", "日用", "住房", "娱乐", "医疗", "学习", "人情", "其他"]


# ---------- 清单 ----------

def due_text(due: str | None, tz: str) -> str:
    """哪天做，按离今天远近说：今天 / 明天 / 后天 / 已过 2 天 / 12月20日（周六）。"""
    if not due:
        return ""
    try:
        d = date.fromisoformat(due)
    except ValueError:
        return ""
    n = (d - now_local(tz).date()).days
    if n < 0:
        return f"已过 {-n} 天"
    if n <= 2:
        return ("今天", "明天", "后天")[n]
    from .goals import day_text

    return day_text(due)


def parse_due(text: str | None, user: User) -> str | None:
    """模型和小程序传来的日期：YYYY-MM-DD；空字符串 = 不定哪天。"""
    t = (text or "").strip()
    if not t:
        return None
    try:
        d = date.fromisoformat(t[:10])
    except ValueError:
        raise ValueError("日期要写成 YYYY-MM-DD") from None
    if (d - now_local(user.timezone).date()).days > 366:
        raise ValueError("最多排到一年以后")
    return d.isoformat()


def list_item_out(i: ListItem, tz: str, by: str | None = None) -> dict:
    """by：共享清单里别人加的项，写是谁加的。"""
    return {
        "id": i.id,
        "list": i.list_name,
        "content": i.content,
        "done": i.done,
        "due": i.due,
        "due_text": due_text(i.due, tz),
        "shared": i.shared_list_id is not None,
        "by": by,
        "created_at": iso_local(i.created_at, tz),
        "done_at": iso_local(i.done_at, tz),
    }


async def _visible(s: AsyncSession, user: User):
    """我能看到的清单项：自己的私人项 + 家庭共享清单里的项。返回 (条件, 共享清单 {id: 名字})。"""
    from . import family

    shared = await family.shared_ids(s, user)
    cond = (ListItem.user_id == user.id) & ListItem.shared_list_id.is_(None)
    if shared:
        cond = cond | ListItem.shared_list_id.in_(list(shared))
    return cond, shared


async def can_edit(s: AsyncSession, user: User, item: ListItem) -> bool:
    if item.shared_list_id is None:
        return item.user_id == user.id
    from . import family

    return item.shared_list_id in await family.shared_ids(s, user)


async def add_items(s: AsyncSession, user: User, list_name: str, contents: list[str],
                    due: str | None = None) -> list[ListItem]:
    from . import family

    name = list_name.strip()[:32] or "待办"
    shared_id = next((sid for sid, n in (await family.shared_ids(s, user)).items() if n == name), None)
    out = []
    for c in contents:
        c = (c or "").strip()[:200]
        if not c:
            continue
        item = ListItem(user_id=user.id, list_name=name, content=c, shared_list_id=shared_id, due=due)
        s.add(item)
        out.append(item)
    await s.flush()
    return out


async def find_items(s: AsyncSession, user: User, list_name: str | None, words: list[str], *, open_only=True):
    cond, _ = await _visible(s, user)
    q = select(ListItem).where(cond)
    if list_name:
        q = q.where(ListItem.list_name == list_name)
    if open_only:
        q = q.where(ListItem.done.is_(False))
    items = (await s.execute(q)).scalars().all()
    hits = []
    for w in words:
        w = (w or "").strip()
        exact = [i for i in items if i.content == w]
        hits += exact or [i for i in items if w and (w in i.content or i.content in w)][:1]
    return list(dict.fromkeys(hits))


async def lists_overview(s: AsyncSession, user: User, *, recent_done_days: int = 7) -> list[dict]:
    from . import family

    cutoff = utcnow() - timedelta(days=recent_done_days)
    cond, shared = await _visible(s, user)
    rows = (
        await s.execute(
            select(ListItem)
            .where(cond)
            .where((ListItem.done.is_(False)) | (ListItem.done_at >= cutoff))
            .order_by(ListItem.done, ListItem.created_at.desc())
        )
    ).scalars().all()
    names: dict[int, str] = {}
    if shared:
        m = await family.membership(s, user)
        names = await family.labels(s, m.family_id) if m else {}
    groups: dict[str, list] = {}
    shared_names = set(shared.values())
    for i in rows:
        by = names.get(i.user_id) or "家人" if (i.shared_list_id and i.user_id != user.id) else None
        # 和共享清单同名的私人项单独一组，免得以为家人也看得到
        key = i.list_name if (i.shared_list_id or i.list_name not in shared_names) else f"{i.list_name}（只有我）"
        groups.setdefault(key, []).append(list_item_out(i, user.timezone, by))
    for name in shared_names:
        groups.setdefault(name, [])  # 共享了但还空着的清单也列出来
    return [{"name": k, "items": v, "shared": k in shared_names} for k, v in groups.items()]


async def todo_day(s: AsyncSession, user: User, day: str | None = None, *, carry_over: bool = True) -> list[dict]:
    """某天要做的清单项，按清单分组，组的先后按用户加进去的先后（他怎么分的组就怎么排）。
    carry_over：把最近一周排了日子、还没做完的也带上（显示「已过 N 天」）；今天做完的也留着，打了勾显示。"""
    tz = user.timezone
    day = day or now_local(tz).date().isoformat()
    cond, _ = await _visible(s, user)
    start = local_to_utc(datetime.fromisoformat(day), tz)
    oldest = (date.fromisoformat(day) - timedelta(days=7)).isoformat()  # 只往回带一周，太久的留在清单页
    rows = (
        await s.execute(
            select(ListItem).where(cond, ListItem.due.is_not(None))
            .where((ListItem.due == day) | ((ListItem.due < day) & (ListItem.due >= oldest) & ListItem.done.is_(False))
                   if carry_over else ListItem.due == day)
            .where(ListItem.done.is_(False) | (ListItem.done_at >= start))
            .order_by(ListItem.created_at, ListItem.id)
        )
    ).scalars().all()
    groups: dict[str, list] = {}
    for i in rows:
        groups.setdefault(i.list_name, []).append(list_item_out(i, tz))
    return [{"name": k, "items": v} for k, v in groups.items()]


async def week_counts(s: AsyncSession, user: User, days: int = 7) -> list[dict]:
    """从今天起每天还有几件没做（今天算上最近一周过期没做的），给一周日期条用。"""
    tz = user.timezone
    today = now_local(tz).date()
    last = (today + timedelta(days=days - 1)).isoformat()
    oldest = (today - timedelta(days=7)).isoformat()
    cond, _ = await _visible(s, user)
    rows = (await s.execute(
        select(ListItem.due).where(cond, ListItem.done.is_(False), ListItem.due >= oldest, ListItem.due <= last)
    )).scalars().all()
    count: dict[str, int] = {}
    for d in rows:
        key = max(d, today.isoformat())  # 过期没做的都算到今天
        count[key] = count.get(key, 0) + 1
    out = []
    for i in range(days):
        d = today + timedelta(days=i)
        out.append({"day": d.isoformat(), "count": count.get(d.isoformat(), 0)})
    return out


def render_todo(groups: list[dict], limit: int = 12) -> str:
    """给模型和推送看的文字：每组一行。"""
    lines, n = [], 0
    for g in groups:
        items = [i for i in g["items"] if not i["done"]]
        if not items or n >= limit:
            continue
        shown = items[: limit - n]
        n += len(shown)
        lines.append(f"- {g['name']}：" + "；".join(
            i["content"] + (f"（{i['due_text']}）" if i["due_text"].startswith("已过") else "") for i in shown))
    return "\n".join(lines)


# ---------- 记账 ----------

def expense_out(e: Expense, tz: str) -> dict:
    return {
        "id": e.id,
        "amount": e.amount_cents / 100,
        "category": e.category,
        "note": e.note,
        "spent_at": iso_local(e.spent_at, tz),
    }


async def add_expense(s, user: User, amount: float, category: str, note: str = "", spent_at: datetime | None = None):
    cents = round(float(amount) * 100)
    if cents <= 0 or cents > 100_000_000:
        raise ValueError("金额不对")
    e = Expense(
        user_id=user.id,
        amount_cents=cents,
        category=category if category in CATEGORIES else "其他",
        note=(note or "").strip()[:200],
        spent_at=spent_at or utcnow(),
    )
    s.add(e)
    await s.flush()
    from . import automations

    await automations.emit_safe(s, user, "expense", {"amount": cents / 100, "category": e.category, "note": e.note},
                                f"记了一笔：{e.category} {cents / 100:g} 元" + (f"（{e.note[:30]}）" if e.note else ""),
                                dedupe=f"e{e.id}")
    return e


def month_range(user: User, month: str | None) -> tuple[str, datetime, datetime]:
    """month 形如 2026-11；返回 (月份, 开始 UTC, 结束 UTC)。"""
    today = now_local(user.timezone)
    if month:
        y, m = (int(x) for x in month.split("-")[:2])
    else:
        y, m = today.year, today.month
    start = datetime(y, m, 1)
    end = datetime(y + (m == 12), m % 12 + 1, 1)
    return f"{y:04d}-{m:02d}", local_to_utc(start, user.timezone), local_to_utc(end, user.timezone)


def period_range(user: User, period: str) -> tuple[str, datetime, datetime]:
    today = now_local(user.timezone).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    if period == "today":
        return "今天", local_to_utc(today, user.timezone), local_to_utc(today + timedelta(days=1), user.timezone)
    if period == "week":
        start = today - timedelta(days=today.weekday())
        return "本周", local_to_utc(start, user.timezone), local_to_utc(start + timedelta(days=7), user.timezone)
    if period == "last_month":
        first = today.replace(day=1)
        prev = (first - timedelta(days=1)).replace(day=1)
        _, a, b = month_range(user, f"{prev.year}-{prev.month}")
        return "上个月", a, b
    label, a, b = month_range(user, None)
    return "本月", a, b


async def expense_summary(s, user: User, start: datetime, end: datetime, *, with_items: bool = True) -> dict:
    rows = (
        await s.execute(
            select(Expense)
            .where(Expense.user_id == user.id, Expense.spent_at >= start, Expense.spent_at < end)
            .order_by(Expense.spent_at.desc())
        )
    ).scalars().all()
    by_cat: dict[str, int] = {}
    for e in rows:
        by_cat[e.category] = by_cat.get(e.category, 0) + e.amount_cents
    out = {
        "total": sum(by_cat.values()) / 100,
        "by_category": [{"category": k, "total": v / 100} for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])],
    }
    if with_items:
        out["items"] = [expense_out(e, user.timezone) for e in rows]
    return out


# ---------- 习惯 ----------

def today_str(user: User) -> str:
    return now_local(user.timezone).strftime("%Y-%m-%d")


async def habit_out(s, user: User, h: Habit) -> dict:
    days = set(
        (await s.execute(select(HabitCheckin.day).where(HabitCheckin.habit_id == h.id))).scalars().all()
    )
    today = now_local(user.timezone).date()
    last7 = [(today - timedelta(days=6 - i)).isoformat() in days for i in range(7)]
    streak = 0
    d: date = today if today.isoformat() in days else today - timedelta(days=1)
    while d.isoformat() in days:
        streak += 1
        d -= timedelta(days=1)
    return {
        "id": h.id,
        "name": h.name,
        "remind_time": h.remind_time,
        "streak": streak,
        "total": len(days),
        "done_today": today.isoformat() in days,
        "last7": last7,
    }


async def find_habit(s, user: User, name: str) -> Habit | None:
    habits = (
        await s.execute(select(Habit).where(Habit.user_id == user.id, Habit.archived.is_(False)))
    ).scalars().all()
    name = (name or "").strip()
    for h in habits:
        if h.name == name:
            return h
    for h in habits:
        if name and (name in h.name or h.name in name):
            return h
    return None


async def create_habit(s, user: User, name: str, remind_time: str | None) -> Habit:
    name = name.strip()[:32]
    if not name:
        raise ValueError("习惯要有名字")
    existing = await find_habit(s, user, name)
    if existing and existing.name == name:
        return existing
    h = Habit(user_id=user.id, name=name, remind_time=None)
    s.add(h)
    await s.flush()
    if remind_time:
        await set_habit_reminder(s, user, h, remind_time)
    return h


async def set_habit_reminder(s, user: User, h: Habit, remind_time: str | None) -> None:
    """每天这个点问一句打卡没；今天已打过就不问。"""
    old = (
        await s.execute(select(Reminder).where(Reminder.habit_id == h.id, Reminder.status == "active"))
    ).scalars().all()
    for r in old:
        r.status, r.next_fire_at = "cancelled", None
    h.remind_time = None
    if remind_time:
        hh, mm = (int(x) for x in remind_time.split(":")[:2])
        rule = {"freq": "daily", "time": f"{hh:02d}:{mm:02d}", "weekdays": None, "day": None}
        h.remind_time = rule["time"]
        s.add(
            Reminder(
                user_id=user.id, title=h.name, kind="habit", habit_id=h.id, repeat=rule, timezone=user.timezone,
                next_fire_at=next_fire(rule, user.timezone, utcnow()), require_confirm=True,
            )
        )
    await s.flush()


async def checkin(s, user: User, h: Habit, day: str | None = None) -> bool:
    """打卡；已打过返回 False。"""
    day = day or today_str(user)
    exists = (
        await s.execute(select(func.count()).select_from(HabitCheckin).where(HabitCheckin.habit_id == h.id, HabitCheckin.day == day))
    ).scalar_one()
    if exists:
        return False
    s.add(HabitCheckin(habit_id=h.id, user_id=user.id, day=day))
    await s.flush()
    return True


async def checked_today(s, user: User, habit_id: int) -> bool:
    n = (
        await s.execute(
            select(func.count()).select_from(HabitCheckin).where(
                HabitCheckin.habit_id == habit_id, HabitCheckin.day == today_str(user)
            )
        )
    ).scalar_one()
    return bool(n)


def parse_local_day(text: str, user: User) -> str:
    d = datetime.strptime(text.strip()[:10], "%Y-%m-%d")
    if d.replace(tzinfo=tzinfo(user.timezone)) > now_local(user.timezone):
        raise ValueError("不能给将来的日子打卡")
    return d.strftime("%Y-%m-%d")

