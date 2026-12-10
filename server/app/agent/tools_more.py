"""第二批工具：主动跟进、清单、记账、习惯、联网信息、帮家人设提醒。

由 tools.py 在末尾导入并注册。执行函数签名同 tools.py：(s, user, args) -> (给模型的结果, 给前端的 action)。
"""

from datetime import timedelta

from sqlalchemy import func, select

from ..models import Expense, Proposal, Reminder
from ..schemas import reminder_out
from ..services import invites, proposals, records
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
        "往某个清单里加东西。清单名按用户的说法，如 购物、想看的电影、想读的书、待办；用户自己分了组（工作、科研、实习）就用组名。"
        "说了哪天做（明天、周五）就填 due，会出现在那天的「今天要做」和早报里。",
        {"list": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}},
         "due": {"type": "string", "description": "哪天做，YYYY-MM-DD（按当前时间换算「明天」「周五」）；不定哪天就不填"}},
        ["list", "items"],
    ),
    _fn(
        "set_list_items_due",
        "改清单项哪天做（挪到明天、改到周五、不定哪天了）。",
        {"items": {"type": "array", "items": {"type": "string"}, "description": "清单项的原话或其中几个字"},
         "list": {"type": "string", "description": "可空，空则在所有清单里找"},
         "due": {"type": "string", "description": "YYYY-MM-DD；传空字符串表示不定哪天"}},
        ["items", "due"],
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

TOOLS += [
    _fn(
        "propose_actions",
        "先问再做：把想替用户办的几件事列成一张确认卡片，等用户点头再执行。"
        "从图片、文件、链接里看出来的事，以及替用户联系别人的事（create_invite），必须走这里。",
        {
            "summary": {"type": "string", "description": "一句话说明，如「从家长会通知里找到这些，要我办吗？」"},
            "actions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "tool": {"type": "string", "description": "要执行的工具名，如 create_reminder"},
                        "args": {"type": "object", "description": "那个工具的参数"},
                        "label": {"type": "string", "description": "给用户看的一行，如「设提醒：12月3日 14:00 家长会」"},
                    },
                    "required": ["tool", "args", "label"],
                },
            },
        },
        ["summary", "actions"],
    ),
    _fn(
        "decide_proposal",
        "用户在聊天里回复了对确认卡片的意见（「好」「都办」「第二个不用」「不用了」）时调用。",
        {
            "proposal_id": {"type": "integer", "description": "即 [p5] 里的 5"},
            "approve": {"type": "boolean"},
            "indexes": {"type": "array", "items": {"type": "integer"}, "description": "只办其中几项时填（从 0 开始）；全办不填"},
        },
        ["proposal_id", "approve"],
    ),
    _fn(
        "create_watch",
        "帮用户盯着一件事：定时去查（搜索、读网页、查天气），有变化或满足条件才通知。如机票降价、公告更新、快递到了、明天要下雨。",
        {
            "what": {"type": "string", "description": "盯什么，10 字左右，如「上海到东京机票」"},
            "check": {"type": "string", "description": "怎么查、什么情况算值得告诉用户，如「搜 12/20 上海到东京最低价，低于 1500 元就通知」。用户给了链接就把网址原样写进来（「读 https://item.jd.com/… 的京东价，低于 2000 就通知」），到时候才知道去哪查"},
            "every_hours": {"type": "integer", "minimum": 3, "maximum": 24, "description": "多久查一次，默认 6"},
            "days": {"type": "integer", "minimum": 1, "maximum": 30, "description": "盯几天，默认 7"},
            "stop_after_notify": {"type": "boolean", "description": "通知一次就停（默认 true）；持续关注的设 false"},
        },
        ["what", "check"],
    ),
]

READONLY = {"show_lists", "expense_summary", "habit_stats", "web_search", "get_weather", "read_webpage"}
WATCH_MAX = 5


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


def _list_action(name, added=(), done=(), removed=(), added_ids=(), done_ids=()):
    return {"type": "list_changed", "list": name, "added": list(added), "done": list(done), "removed": list(removed),
            "added_ids": list(added_ids), "done_ids": list(done_ids)}


async def add_list_items(s, user, args):
    name = (args.get("list") or "待办").strip()
    try:
        due = records.parse_due(args.get("due"), user)
    except ValueError as e:
        raise ToolError(str(e)) from None
    items = await records.add_items(s, user, name, args.get("items") or [], due=due)
    if not items:
        raise ToolError("没有要加的东西")
    out = {"ok": True, "list": name, "added": [i.content for i in items]}
    if due:
        out["due"] = records.due_text(due, user.timezone)
    return out, _list_action(name, added=[i.content for i in items], added_ids=[i.id for i in items])


async def set_list_items_due(s, user, args):
    try:
        due = records.parse_due(args.get("due"), user)
    except ValueError as e:
        raise ToolError(str(e)) from None
    hits = await records.find_items(s, user, args.get("list"), args.get("items") or [])
    if not hits:
        raise ToolError("清单里没找到这些（做完的不能改日子）")
    for i in hits:
        i.due = due
    await s.flush()
    return {"ok": True, "changed": [i.content for i in hits], "due": records.due_text(due, user.timezone) or "不定哪天"}, None


async def check_list_items(s, user, args):
    hits = await records.find_items(s, user, args.get("list"), args.get("items") or [])
    if not hits:
        raise ToolError("清单里没找到这些")
    for i in hits:
        i.done, i.done_at = True, utcnow()
    await s.flush()
    name = hits[0].list_name
    return {"ok": True, "done": [i.content for i in hits]}, _list_action(
        name, done=[i.content for i in hits], done_ids=[i.id for i in hits])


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
        "lists": [{"name": g["name"], "open": [i["content"] + (f"（{i['due_text']}）" if i["due_text"] else "")
                                               for i in g["items"] if not i["done"]],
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
    from ..services import money

    budget = await money.budget_status(s, user, e.category)
    return {"ok": True, "expense_id": e.id, "month_total": month["total"], "budget": budget,
            "hint": "预算用到 80% 以上就顺口提一句" if budget else ""}, {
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
    action = {"type": "habit_checked", "habit": out, "day": day or records.today_str(user)} if new else None
    return {"ok": True, "already": not new, "streak": out["streak"]}, action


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
    if not out.get("ok"):
        return out, None
    from urllib.parse import urlparse

    top = [{"title": r.get("title", "")[:80], "url": r.get("url", ""),
            "site": (urlparse(r.get("url", "")).hostname or "").removeprefix("www.")} for r in out.get("results", [])[:3]]
    return out, {"type": "searched", "query": q, "results": top}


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
    return {"ok": True, "city": name, **w}, {"type": "weather", "weather": info.weather_card(name, w)}


async def read_webpage(s, user, args):
    out = await info.read_webpage(args.get("url") or "")
    if not out.get("ok"):
        return out, None
    return out, {"type": "read", "url": out["url"], "title": (out.get("title") or "")[:80], "site": out.get("site", ""),
                 "image": out.get("image", "")}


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


async def propose_actions(s, user, args):
    from .tools import can_propose

    items = []
    for a in args.get("actions") or []:
        tool = (a or {}).get("tool")
        if not can_propose(tool):
            raise ToolError(f"{tool} 不能放进确认卡片")
        if not isinstance(a.get("args"), dict):
            raise ToolError("每一项都要有 args 对象")
        items.append({"tool": tool, "args": a["args"], "label": (a.get("label") or tool)[:80]})
    if not items:
        raise ToolError("没有要办的事")
    p = Proposal(user_id=user.id, summary=(args.get("summary") or "要我办这些吗？")[:300], items=items[:8])
    s.add(p)
    await s.flush()
    return {"ok": True, "proposal_id": p.id,
            "hint": "卡片已发出，等用户点头。服务号里请用户回「好」或「不用」，也可以只办其中几项"}, {
        "type": "proposal_created", "proposal": proposals.proposal_out(p, user.timezone)}


async def decide_proposal(s, user, args):
    p = await s.get(Proposal, int(args.get("proposal_id") or 0))
    if p is None or p.user_id != user.id:
        raise ToolError("找不到这张确认卡片")
    try:
        done = await proposals.decide(s, user, p, bool(args.get("approve")), args.get("indexes"))
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = proposals.proposal_out(p, user.timezone)
    return {"ok": True, "status": out["status"], "results": out["results"]}, {
        "type": "proposal_decided", "proposal": out, "actions": done}


async def create_watch(s, user, args):
    n = (
        await s.execute(
            select(func.count()).select_from(Reminder).where(
                Reminder.user_id == user.id, Reminder.kind == "watch", Reminder.status == "active"
            )
        )
    ).scalar_one()
    if n >= WATCH_MAX:
        raise ToolError(f"已经在盯 {WATCH_MAX} 件事了，先停掉一件")
    check = (args.get("check") or "").strip()
    if not check:
        raise ToolError("要说清楚盯什么、什么情况算变化")
    every = max(3, min(24, int(args.get("every_hours") or 6)))
    days = max(1, min(30, int(args.get("days") or 7)))
    now_l = to_local(utcnow(), user.timezone)
    rule = {"freq": "hourly", "every": every, "time": f"{now_l:%H:%M}", "weekdays": None, "day": None}
    r = Reminder(
        user_id=user.id, title=(args.get("what") or "盯着").strip()[:100], kind="watch", prompt=check, repeat=rule,
        timezone=user.timezone, require_confirm=False, stop_after_notify=args.get("stop_after_notify", True) is not False,
        ends_at=utcnow() + timedelta(days=days),
        next_fire_at=utcnow() + timedelta(minutes=1),  # 先马上查一次，记下现在的情况
    )
    s.add(r)
    await s.flush()  # 之后由提醒引擎按 rule 排下一次
    return {"ok": True, "every_hours": every, "days": days}, {"type": "watch_created", "reminder": reminder_out(r)}


EXECUTORS = {
    "schedule_followup": schedule_followup,
    "add_list_items": add_list_items,
    "set_list_items_due": set_list_items_due,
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
    "propose_actions": propose_actions,
    "decide_proposal": decide_proposal,
    "create_watch": create_watch,
}
