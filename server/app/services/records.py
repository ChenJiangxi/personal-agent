"""清单、记账、习惯。模型工具和小程序接口共用这里的逻辑。"""

import re
from datetime import date, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Expense, FocusSession, Habit, HabitCheckin, ListItem, Reminder, User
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


_UNSET = object()

_TIME_LIST_RE = re.compile(
    r"^(?:"
    r"(?:今|明|后|大后)(?:天|日|晚|早|上午|下午|晚上|晚间)?"
    r"|(?:这|本|下)(?:几天|周|星期|个月|月|周末)"
    r"|最近|近期|近日|当天|这两天|近几天"
    r"|\d{1,2}[月./-]\d{1,2}[日号]?"
    r"|(?:本|下)?(?:周|星期)[一二三四五六日天]"
    r")$"
)
_SPACE_RE = re.compile(r"\s+")
_EDGE_PUNCT = " \t\r\n，。、；：！？,.!?;:·•-—"
_LATIN_TOKEN_RE = re.compile(r"[a-z0-9]{4,}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_STOP_BIGRAMS = {
    "一下", "一个", "一份", "一件", "一些", "可以", "需要", "准备", "完成", "开始",
    "继续", "今天", "明天", "后天", "这几", "几天", "时候", "东西", "事情", "工作",
    "任务", "待办", "专门", "系统", "性地", "学习", "应用", "一下", "起来", "搞一",
}


def normalize_list_name(list_name: str | None, *, shared_names: set[str] | None = None) -> str:
    """规范化清单名：把「今天 / 明天 / 这几天 / 本周」等纯时间词归入「待办」，避免同任务拆到多个时间清单。"""
    name = (list_name or "").strip()[:32]
    if not name:
        return "待办"
    if shared_names and name in shared_names:
        return name
    if _TIME_LIST_RE.match(name):
        return "待办"
    return name


def _norm_content(text: str) -> str:
    t = (text or "").strip(_EDGE_PUNCT).lower()
    return _SPACE_RE.sub("", t)


def _is_subseq(short: str, long: str) -> bool:
    it = iter(long)
    return all(ch in it for ch in short)


def _cjk_bigrams(norm: str) -> set[str]:
    out: set[str] = set()
    for run in _CJK_RUN_RE.findall(norm):
        for idx in range(len(run) - 1):
            bg = run[idx:idx + 2]
            if bg not in _STOP_BIGRAMS:
                out.add(bg)
    return out


def _looks_similar(a: str, b: str) -> bool:
    """判断两条任务是否存在明显语义/关键词重叠（仅用于返回近重复提示，不自动删除）。"""
    na, nb = _norm_content(a), _norm_content(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 2 and short in long:
        return True
    if len(short) >= 3 and _is_subseq(short, long):
        return True
    latin_a = set(_LATIN_TOKEN_RE.findall(na))
    latin_b = set(_LATIN_TOKEN_RE.findall(nb))
    if latin_a & latin_b:
        return True
    bg_a, bg_b = _cjk_bigrams(na), _cjk_bigrams(nb)
    if len(bg_a & bg_b) >= 2:
        return True
    return False


async def add_items_ex(
    s: AsyncSession,
    user: User,
    list_name: str,
    contents: list[str],
    due: str | None = None,
) -> tuple[list[ListItem], list[ListItem], list[dict]]:
    """新增清单项：自动归并时间词清单名、跨清单大小写无关去重，并返回疑似语义近重复项供模型合并。

    返回 (新创建列表, 命中既有未完成项列表, 疑似近重复提示列表)。
    """
    from . import family

    shared_map = await family.shared_ids(s, user)
    shared_names = set(shared_map.values())
    name = normalize_list_name(list_name, shared_names=shared_names)
    shared_id = next((sid for sid, n in shared_map.items() if n == name), None)

    scope_cond = (
        ListItem.shared_list_id == shared_id
        if shared_id is not None
        else (ListItem.user_id == user.id) & ListItem.shared_list_id.is_(None)
    )
    open_rows = (
        await s.execute(
            select(ListItem)
            .where(scope_cond, ListItem.done.is_(False))
            .order_by(ListItem.created_at, ListItem.id)
        )
    ).scalars().all()
    by_norm: dict[str, ListItem] = {}
    for row in open_rows:
        by_norm.setdefault(_norm_content(row.content), row)

    created: list[ListItem] = []
    reused: list[ListItem] = []
    possible_dupes: list[dict] = []
    seen_dupe_ids: set[int] = set()
    existing_open = list(open_rows)

    for raw in contents:
        c = (raw or "").strip()[:200]
        if not c:
            continue
        norm = _norm_content(c)
        existing = by_norm.get(norm)
        if existing is not None:
            if due and existing.due != due:
                existing.due = due
            if _TIME_LIST_RE.match(existing.list_name or ""):
                existing.list_name = name
            if existing not in reused and existing not in created:
                reused.append(existing)
            continue

        for row in existing_open:
            if row.id is None or row.id in seen_dupe_ids:
                continue
            if _looks_similar(c, row.content):
                seen_dupe_ids.add(row.id)
                possible_dupes.append({
                    "id": row.id,
                    "list": row.list_name,
                    "content": row.content,
                    "due": due_text(row.due, user.timezone) or "",
                })
                if len(possible_dupes) >= 5:
                    break

        item = ListItem(user_id=user.id, list_name=name, content=c, shared_list_id=shared_id, due=due)
        s.add(item)
        created.append(item)
        by_norm[norm] = item

    await s.flush()
    return created, reused, possible_dupes


async def add_items(s: AsyncSession, user: User, list_name: str, contents: list[str],
                    due: str | None = None) -> list[ListItem]:
    created, reused, _ = await add_items_ex(s, user, list_name, contents, due=due)
    return [*created, *reused]


async def find_items(
    s: AsyncSession,
    user: User,
    list_name: str | None,
    words: list[str],
    *,
    open_only: bool = True,
    item_ids: list[int] | None = None,
    match_all: bool = False,
):
    cond, _ = await _visible(s, user)
    q = select(ListItem).where(cond)
    if open_only:
        q = q.where(ListItem.done.is_(False))
    hits: list[ListItem] = []
    if item_ids:
        from ..agent.tools import parse_id

        id_set = [pid for x in item_ids if (pid := parse_id(x, "l")) is not None]
        if id_set:
            by_id = {
                i.id: i
                for i in (await s.execute(q.where(ListItem.id.in_(id_set)))).scalars().all()
            }
            for x in id_set:
                if x in by_id:
                    hits.append(by_id[x])
    if words:
        wq = q
        if list_name:
            wq = wq.where(ListItem.list_name == list_name)
        items = (await s.execute(wq)).scalars().all()
        for w in words:
            nw = _norm_content(w)
            if not nw:
                continue
            exact = [i for i in items if _norm_content(i.content) == nw]
            if exact:
                hits += exact
            else:
                fuzzy = [i for i in items if nw in _norm_content(i.content) or _norm_content(i.content) in nw]
                hits += fuzzy if match_all else fuzzy[:1]
    return list(dict.fromkeys(hits))


async def update_item(
    s: AsyncSession,
    user: User,
    item_id: int,
    *,
    content: str | None = None,
    list_name: str | None = None,
    due=_UNSET,
) -> ListItem:
    item = await s.get(ListItem, item_id)
    if item is None or not await can_edit(s, user, item):
        raise ValueError("找不到这条清单项")
    if content is not None:
        c = content.strip()[:200]
        if not c:
            raise ValueError("内容不能为空")
        item.content = c
    if list_name is not None:
        from . import family

        shared_map = await family.shared_ids(s, user)
        name = normalize_list_name(list_name, shared_names=set(shared_map.values()))
        item.list_name = name
        item.shared_list_id = next((sid for sid, n in shared_map.items() if n == name), None)
    if due is not _UNSET:
        item.due = parse_due(due, user)
    await s.flush()
    return item


async def merge_items(
    s: AsyncSession,
    user: User,
    item_ids: list[int],
    *,
    content: str,
    list_name: str | None = None,
    due=_UNSET,
) -> tuple[ListItem, list[ListItem]]:
    """把多条重复清单项合并为一条，保留最早的未完成项与最早有效日期，并迁移专注记录引用。"""
    from ..agent.tools import parse_id

    clean_ids = list(dict.fromkeys(pid for x in item_ids if (pid := parse_id(x, "l")) is not None))
    if len(clean_ids) < 2:
        raise ValueError("至少需要 2 条任务才能合并；改单条请用 update_list_item")
    c = (content or "").strip()[:200]
    if not c:
        raise ValueError("合并后的内容不能为空")

    rows = (await s.execute(select(ListItem).where(ListItem.id.in_(clean_ids)))).scalars().all()
    editable = [r for r in rows if await can_edit(s, user, r)]
    if len(editable) < 2:
        raise ValueError("可合并的任务不足 2 条（部分编号不存在或无权修改）")

    keep = min(editable, key=lambda i: (i.done, i.created_at, i.id))
    removed = [i for i in editable if i.id != keep.id]

    from . import family

    shared_map = await family.shared_ids(s, user)
    shared_names = set(shared_map.values())
    if list_name is not None and list_name.strip():
        target_list = normalize_list_name(list_name, shared_names=shared_names)
    else:
        non_time = [i.list_name for i in editable if i.list_name and not _TIME_LIST_RE.match(i.list_name)]
        target_list = non_time[0] if non_time else "待办"

    keep.content = c
    keep.list_name = target_list
    keep.shared_list_id = next((sid for sid, n in shared_map.items() if n == target_list), None)
    if due is not _UNSET:
        keep.due = parse_due(due, user)
    else:
        dues = sorted(i.due for i in editable if i.due)
        if dues:
            keep.due = dues[0]
    if any(not i.done for i in editable):
        keep.done = False
        keep.done_at = None

    removed_ids = [i.id for i in removed]
    await s.execute(update(FocusSession).where(FocusSession.item_id.in_(removed_ids)).values(item_id=keep.id))
    for r in removed:
        await s.delete(r)
    await s.flush()
    return keep, removed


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


def render_todo(groups: list[dict], limit: int = 12, *, with_ids: bool = False) -> str:
    """给模型和推送看的文字：每组一行。"""
    lines, n = [], 0
    for g in groups:
        items = [i for i in g["items"] if not i["done"]]
        if not items or n >= limit:
            continue
        shown = items[: limit - n]
        n += len(shown)
        lines.append(f"- {g['name']}：" + "；".join(
            (f"[l{i['id']}] " if with_ids else "") + i["content"]
            + (f"（{i['due_text']}）" if i["due_text"].startswith("已过") else "") for i in shown))
    return "\n".join(lines)


async def render_open_lists(s: AsyncSession, user: User, limit: int = 30) -> str:
    """给系统提示词看的全量未完成清单项（带 [l<id>] 编号和日期），让模型新增前直接可见并避免重复。"""
    tz = user.timezone
    cond, _ = await _visible(s, user)
    rows = (
        await s.execute(
            select(ListItem)
            .where(cond, ListItem.done.is_(False))
            .order_by(ListItem.due.is_(None), ListItem.due, ListItem.created_at, ListItem.id)
        )
    ).scalars().all()
    if not rows:
        return ""
    groups: dict[str, list[str]] = {}
    for item in rows[:limit]:
        dt = due_text(item.due, tz)
        label = f"[l{item.id}] {item.content}" + (f"（{dt}）" if dt else "")
        groups.setdefault(item.list_name, []).append(label)
    lines = [f"- {name}：" + "；".join(items) for name, items in groups.items()]
    if len(rows) > limit:
        lines.append(f"- ……另外还有 {len(rows) - limit} 项未完成，需要查看全部时调 show_lists")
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

