"""第二批工具：主动跟进、清单、记账、习惯、联网信息、帮家人设提醒。

由 tools.py 在末尾导入并注册。执行函数签名同 tools.py：(s, user, args) -> (给模型的结果, 给前端的 action)。
"""

from datetime import timedelta

from sqlalchemy import func, select

from ..models import Expense, Reminder
from ..schemas import reminder_out
from ..services import invites, records
from ..timeutil import human_time, local_to_utc, parse_local, to_local, utcnow
from . import info
from .tools import _REPEAT_SCHEMA, ToolError, _fn, _when

# ---------- 定义 ----------

TOOLS = [
    _fn(
        "schedule_followup",
        "约定一个时间主动来问用户某件事的结果或进展（面试、考试、看病、出差回来、减肥进展）。不需要用户回执。",
        {
            "at": {"type": "string", "description": "什么时候来问，本地时间 YYYY-MM-DD HH:MM，放在那件事结束后合适的时间"},
            "about": {"type": "string", "description": "跟进什么，10 字以内，如「面试结果」"},
            "question": {"type": "string", "description": "背景和想问的话，到时你会据此组织一句问候"},
        },
        ["at", "about"],
    ),
    _fn(
        "add_list_items",
        "往某个清单里加东西。清单名按用户的说法，如 购物、想看的电影、想读的书、待办。",
        {"list": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}}},
        ["list", "items"],
    ),
    _fn(
        "check_list_items",
        "把清单里的东西标为完成（买到了、看完了、做完了）。",
        {"list": {"type": "string", "description": "可空，空则在所有清单里找"}, "items": {"type": "array", "items": {"type": "string"}}},
        ["items"],
    ),
    _fn(
        "remove_list_items",
        "从清单里删掉东西（不要了）。",
        {"list": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}}},
        ["items"],
    ),
    _fn("show_lists", "看用户的清单。", {"list": {"type": "string", "description": "可空，空则看全部"}}, []),
    _fn(
        "add_expense",
        "记一笔支出。",
        {
            "amount": {"type": "number", "description": "金额，单位元"},
            "category": {"type": "string", "enum": records.CATEGORIES},
            "note": {"type": "string", "description": "花在什么上，如「午饭」"},
            "at": {"type": "string", "description": "花钱的本地时间 YYYY-MM-DD HH:MM，不说就是现在"},
        },
        ["amount", "category"],
    ),
    _fn(
        "expense_summary",
        "看一段时间花了多少钱、按分类合计。",
        {"period": {"type": "string", "enum": ["today", "week", "month", "last_month"]}},
        ["period"],
    ),
    _fn("delete_expense", "删掉一笔记错的账。", {"expense_id": {"type": "integer"}}, ["expense_id"]),
    _fn(
        "create_habit",
        "建一个要每天打卡的习惯，可选每天几点问一句打卡没。",
        {"name": {"type": "string"}, "remind_time": {"type": "string", "description": "HH:MM，可空"}},
        ["name"],
    ),
    _fn(
        "checkin_habit",
        "给习惯打卡。用户说「今天跑了」「背完单词了」就调用。",
        {"name": {"type": "string"}, "date": {"type": "string", "description": "补打卡的日期 YYYY-MM-DD，不说就是今天"}},
        ["name"],
    ),
    _fn("habit_stats", "看习惯的连续天数和最近打卡情况。", {"name": {"type": "string", "description": "可空，空则看全部"}}, []),
    _fn("web_search", "联网搜索。问到新闻、实时信息、你不确定的事实时用。", {"query": {"type": "string"}}, ["query"]),
    _fn(
        "get_weather",
        "查天气。不给城市就用用户设置里的城市。",
        {"city": {"type": "string"}, "days": {"type": "integer", "minimum": 1, "maximum": 7}},
        [],
    ),
    _fn("read_webpage", "读一个网页或公众号文章的正文。用户发来链接时用。", {"url": {"type": "string"}}, ["url"]),
    _fn(
        "create_invite",
        "帮用户给家人或朋友设提醒（如「提醒我妈每天早上吃药」）。生成一张卡片，用户转发给对方，对方点开接受后才生效，之后对方确认或错过都会告诉用户。",
        {
            "for_label": {"type": "string", "description": "用户怎么称呼对方，如「妈妈」"},
            "from_label": {"type": "string", "description": "对方看到的发起人称呼，从对方角度说，如「儿子」「女儿」「小王」"},
            "title": {"type": "string", "description": "提醒对方做什么，如「吃降压药」"},
            "at": {"type": "string", "description": "一次性提醒的本地时间 YYYY-MM-DD HH:MM"},
            "repeat": _REPEAT_SCHEMA,
            "note": {"type": "string"},
        },
        ["for_label", "from_label", "title"],
    ),
]

READONLY = {"show_lists", "expense_summary", "habit_stats", "web_search", "get_weather", "read_webpage"}


# ---------- 执行 ----------

async def schedule_followup(s, user, args):
    from ..config import get_settings

    if not user.followups_enabled:
        raise ToolError("用户关掉了主动跟进，不要约")
    when = _when(args.get("at") or "", user.timezone)
    day_start = local_to_utc(
        to_local(when, user.timezone).replace(hour=0, minute=0, second=0, tzinfo=None), user.timezone
    )
    n = (
        await s.execute(
            select(func.count()).select_from(Reminder).where(
                Reminder.user_id == user.id, Reminder.kind == "followup", Reminder.status == "active",
                Reminder.next_fire_at >= day_start, Reminder.next_fire_at < day_start + timedelta(days=1),
            )
        )
    ).scalar_one()
    if n >= get_settings().followup_daily_max:
        raise ToolError("那天已经约了够多的跟进，换一天或者不约")
    r = Reminder(
        user_id=user.id, title=(args.get("about") or "问问近况").strip()[:100], kind="followup",
        prompt=(args.get("question") or "").strip(), at=when, next_fire_at=when, timezone=user.timezone,
        require_confirm=False,
    )
    s.add(r)
    await s.flush()
    return {"ok": True, "when": human_time(when, user.timezone)}, {"type": "followup_scheduled", "reminder": reminder_out(r)}


def _list_action(name, added=(), done=(), removed=()):
    return {"type": "list_changed", "list": name, "added": list(added), "done": list(done), "removed": list(removed)}


async def add_list_items(s, user, args):
    name = (args.get("list") or "待办").strip()
    items = await records.add_items(s, user, name, args.get("items") or [])
    if not items:
        raise ToolError("没有要加的东西")
    return {"ok": True, "list": name, "added": [i.content for i in items]}, _list_action(name, added=[i.content for i in items])


async def check_list_items(s, user, args):
    hits = await records.find_items(s, user, args.get("list"), args.get("items") or [])
    if not hits:
        raise ToolError("清单里没找到这些")
    for i in hits:
        i.done, i.done_at = True, utcnow()
    await s.flush()
    name = hits[0].list_name
    return {"ok": True, "done": [i.content for i in hits]}, _list_action(name, done=[i.content for i in hits])


async def remove_list_items(s, user, args):
    hits = await records.find_items(s, user, args.get("list"), args.get("items") or [], open_only=False)
    if not hits:
        raise ToolError("清单里没找到这些")
    name = hits[0].list_name
    names = [i.content for i in hits]
    for i in hits:
        await s.delete(i)
    await s.flush()
    return {"ok": True, "removed": names}, _list_action(name, removed=names)


async def show_lists(s, user, args):
    groups = await records.lists_overview(s, user)
    want = (args.get("list") or "").strip()
    if want:
        groups = [g for g in groups if g["name"] == want]
    return {
        "ok": True,
        "lists": [{"name": g["name"], "open": [i["content"] for i in g["items"] if not i["done"]],
                   "done_recently": [i["content"] for i in g["items"] if i["done"]]} for g in groups],
    }, None


async def add_expense(s, user, args):
    spent = None
    if args.get("at"):
        try:
            spent = local_to_utc(parse_local(args["at"]), user.timezone)
        except ValueError as e:
            raise ToolError(str(e)) from None
    try:
        e = await records.add_expense(s, user, args.get("amount") or 0, args.get("category") or "其他",
                                      args.get("note") or "", spent)
    except ValueError as err:
        raise ToolError(str(err)) from None
    label, start, end = records.month_range(user, None)
    month = await records.expense_summary(s, user, start, end, with_items=False)
    return {"ok": True, "expense_id": e.id, "month_total": month["total"]}, {
        "type": "expense_added", "expense": records.expense_out(e, user.timezone)}


async def expense_summary(s, user, args):
    label, start, end = records.period_range(user, args.get("period") or "month")
    out = await records.expense_summary(s, user, start, end, with_items=False)
    recent = (
        await s.execute(
            select(Expense).where(Expense.user_id == user.id, Expense.spent_at >= start, Expense.spent_at < end)
            .order_by(Expense.spent_at.desc()).limit(10)
        )
    ).scalars().all()
    out["recent"] = [f"{human_time(e.spent_at, user.timezone)} {e.category} {e.amount_cents / 100:g} 元 {e.note}" for e in recent]
    return {"ok": True, "period": label, **out}, None


async def delete_expense(s, user, args):
    e = await s.get(Expense, int(args.get("expense_id") or 0))
    if e is None or e.user_id != user.id:
        raise ToolError("找不到这笔账")
    await s.delete(e)
    await s.flush()
    return {"ok": True}, None


async def create_habit(s, user, args):
    try:
        h = await records.create_habit(s, user, args.get("name") or "", args.get("remind_time"))
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = await records.habit_out(s, user, h)
    return {"ok": True, "habit": out}, {"type": "habit_created", "habit": out}


async def checkin_habit(s, user, args):
    h = await records.find_habit(s, user, args.get("name") or "")
    if h is None:
        raise ToolError("没有这个习惯，要先建一个吗")
    day = None
    if args.get("date"):
        try:
            day = records.parse_local_day(args["date"], user)
        except ValueError as e:
            raise ToolError(str(e)) from None
    new = await records.checkin(s, user, h, day)
    out = await records.habit_out(s, user, h)
    return {"ok": True, "already": not new, "streak": out["streak"]}, {"type": "habit_checked", "habit": out}


async def habit_stats(s, user, args):
    from ..models import Habit

    if args.get("name"):
        h = await records.find_habit(s, user, args["name"])
        habits = [h] if h else []
    else:
        habits = (await s.execute(select(Habit).where(Habit.user_id == user.id, Habit.archived.is_(False)))).scalars().all()
    return {"ok": True, "habits": [await records.habit_out(s, user, h) for h in habits]}, None


async def web_search(s, user, args):
    q = (args.get("query") or "").strip()
    if not q:
        raise ToolError("要搜什么")
    out = await info.web_search(q)
    return out, ({"type": "searched", "query": q} if out.get("ok") else None)


async def get_weather(s, user, args):
    city = (args.get("city") or "").strip()
    if city and city != user.city:
        geo = await info.geocode(city)
        if geo is None:
            raise ToolError(f"找不到「{city}」")
        lat, lon, name = geo["lat"], geo["lon"], geo["name"]
    elif user.lat is not None:
        lat, lon, name = user.lat, user.lon, user.city
    else:
        raise ToolError("不知道用户在哪个城市，先问一下，再用 update_settings 记下 city")
    try:
        w = await info.weather(lat, lon, int(args.get("days") or 3))
    except Exception:  # noqa: BLE001
        raise ToolError("天气服务暂时不可用") from None
    return {"ok": True, "city": name, **w}, None


async def read_webpage(s, user, args):
    return await info.read_webpage(args.get("url") or ""), None


async def create_invite(s, user, args):
    try:
        inv = await invites.create(
            s, user, for_label=args.get("for_label") or "", from_label=args.get("from_label") or "",
            title=args.get("title") or "", at=args.get("at"), repeat=args.get("repeat"), note=args.get("note") or "",
        )
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = await invites.invite_out(s, inv, user)
    return {"ok": True, "rule": out["rule_text"], "hint": "提醒用户点卡片上的按钮转发给对方，对方接受后才生效"}, {
        "type": "invite_created", "invite": out}


EXECUTORS = {
    "schedule_followup": schedule_followup,
    "add_list_items": add_list_items,
    "check_list_items": check_list_items,
    "remove_list_items": remove_list_items,
    "show_lists": show_lists,
    "add_expense": add_expense,
    "expense_summary": expense_summary,
    "delete_expense": delete_expense,
    "create_habit": create_habit,
    "checkin_habit": checkin_habit,
    "habit_stats": habit_stats,
    "web_search": web_search,
    "get_weather": get_weather,
    "read_webpage": read_webpage,
    "create_invite": create_invite,
}
