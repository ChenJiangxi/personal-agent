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
        "往某个清单里加东西。清单名按主题/场景（如 购物、想看的电影、想读的书、待办、工作、科研），不要用「今天 / 明天 / 这几天 / 本周」这类时间词当清单名，时间一律填 due。"
        "如果上下文里已有未完成的同一件事，请改用 update_list_item、set_list_items_due 或 merge_list_items，不要重复新建。",
        {"list": {"type": "string"}, "items": {"type": "array", "items": {"type": "string"}},
         "due": {"type": "string", "description": "哪天做，YYYY-MM-DD（按当前时间换算「明天」「周五」）；不定哪天就不填"}},
        ["list", "items"],
    ),
    _fn(
        "set_list_items_due",
        "改清单项哪天做（挪到明天、改到周五、不定哪天了）。支持传 item_ids（[l12] 里的 12）或 items 文案。",
        {"items": {"type": "array", "items": {"type": "string"}, "description": "清单项的原话或其中几个字"},
         "item_ids": {"type": "array", "items": {"type": "integer"}, "description": "清单项编号列表，如 [12, 13]"},
         "list": {"type": "string", "description": "可空，空则在所有清单里找"},
         "due": {"type": "string", "description": "YYYY-MM-DD；传空字符串表示不定哪天"}},
        ["due"],
    ),
    _fn(
        "update_list_item",
        "修改一条已有清单项的文案、所属清单或日期（用于给旧任务补充细节、改名字或从错误分组移回「待办」，不要新建重复项）。",
        {"item_id": {"type": "integer", "description": "清单项编号，即 [l12] 里的 12"},
         "content": {"type": "string", "description": "新文案，不改就不传"},
         "list": {"type": "string", "description": "目标清单名（不要用今天/这几天等时间词），不改就不传"},
         "due": {"type": "string", "description": "YYYY-MM-DD；传空字符串表示不定哪天；不改就不传"}},
        ["item_id"],
    ),
    _fn(
        "merge_list_items",
        "把 2 条及以上重复/说同一件事的清单项合并成 1 条，保留更具体的描述与有效日期，自动删掉其余重复项。",
        {"item_ids": {"type": "array", "items": {"type": "integer"}, "minItems": 2,
                      "description": "要合并的清单项编号列表（[l11]、[l13]、[l19] → [11, 13, 19]）"},
         "content": {"type": "string", "description": "合并后保留的一句话，尽量保留更具体的描述"},
         "list": {"type": "string", "description": "合并后放进哪个清单（可空，默认沿用原非时间清单或「待办」）"},
         "due": {"type": "string", "description": "合并后的日期 YYYY-MM-DD（可空，默认保留已有最早日期；传空字符串清空日期）"}},
        ["item_ids", "content"],
    ),
    _fn(
        "check_list_items",
        "把清单里的东西标为完成（买到了、看完了、做完了）。支持传 item_ids（[l12] 里的 12）或 items 文案。",
        {"list": {"type": "string", "description": "可空，空则在所有清单里找"},
         "items": {"type": "array", "items": {"type": "string"}},
         "item_ids": {"type": "array", "items": {"type": "integer"}, "description": "清单项编号列表，如 [12, 20]"}},
        [],
    ),
    _fn(
        "remove_list_items",
        "从清单里删掉东西（不要了、清理重复项）。支持传 item_ids（[l12] 里的 12）或 items 文案。",
        {"list": {"type": "string"},
         "items": {"type": "array", "items": {"type": "string"}},
         "item_ids": {"type": "array", "items": {"type": "integer"}, "description": "清单项编号列表，如 [13, 19]"}},
        [],
    ),
    _fn("show_lists", "看用户的清单（返回每项的 [l编号] 和日期）。", {"list": {"type": "string", "description": "可空，空则看全部"}}, []),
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


def _list_action(name, added=(), done=(), removed=(), added_ids=(), done_ids=(), updated=(), merged=None):
    act = {
        "type": "list_changed", "list": name, "added": list(added), "done": list(done),
        "removed": list(removed), "added_ids": list(added_ids), "done_ids": list(done_ids),
    }
    if updated:
        act["updated"] = list(updated)
    if merged:
        act["merged"] = merged
    return act


def _items_list(val) -> list:
    if val is None:
        return []
    if isinstance(val, str):
        return [val] if val.strip() else []
    if isinstance(val, (list, tuple)):
        return list(val)
    return []


async def add_list_items(s, user, args):
    raw_name = (args.get("list") or "待办").strip()
    try:
        due = records.parse_due(args.get("due"), user)
    except ValueError as e:
        raise ToolError(str(e)) from None
    created, reused, possible_dupes = await records.add_items_ex(s, user, raw_name, _items_list(args.get("items")), due=due)
    if not created and not reused:
        raise ToolError("没有要加的东西")
    actual_list = (created[0] if created else reused[0]).list_name
    out: dict = {
        "ok": True,
        "list": actual_list,
        "added": [f"[l{i.id}] {i.content}" for i in created],
    }
    if reused:
        out["already_exists"] = [f"[l{i.id}] {i.content}" for i in reused]
    if due:
        out["due"] = records.due_text(due, user.timezone)
    if possible_dupes:
        out["possible_duplicates"] = possible_dupes
        out["hint"] = "清单里已有相似未完成项；若是同一件事请立刻用 merge_list_items 把新旧项合并成一条"
    action = (
        _list_action(actual_list, added=[i.content for i in created], added_ids=[i.id for i in created])
        if created else None
    )
    return out, action


async def set_list_items_due(s, user, args):
    try:
        due = records.parse_due(args.get("due"), user)
    except ValueError as e:
        raise ToolError(str(e)) from None
    hits = await records.find_items(
        s, user, args.get("list"), _items_list(args.get("items")), item_ids=args.get("item_ids"),
    )
    if not hits:
        raise ToolError("清单里没找到这些（做完的不能改日子）")
    for i in hits:
        i.due = due
    await s.flush()
    return {"ok": True, "changed": [f"[l{i.id}] {i.content}" for i in hits],
            "due": records.due_text(due, user.timezone) or "不定哪天"}, None


async def update_list_item(s, user, args):
    from .tools import parse_id

    item_id = parse_id(args.get("item_id"), "l")
    if item_id is None:
        raise ToolError("缺少有效的 item_id")
    kwargs: dict = {}
    if "content" in args and args.get("content") is not None:
        kwargs["content"] = str(args["content"])
    if "list" in args and args.get("list") is not None:
        kwargs["list_name"] = str(args["list"])
    if "due" in args and args.get("due") is not None:
        kwargs["due"] = str(args["due"])
    if not kwargs:
        raise ToolError("请至少传入 content、list 或 due 之一")
    try:
        item = await records.update_item(s, user, item_id, **kwargs)
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = {
        "ok": True,
        "item": {
            "id": item.id, "list": item.list_name, "content": item.content,
            "due": records.due_text(item.due, user.timezone) or "不定哪天",
        },
    }
    return out, _list_action(item.list_name, updated=[item.content])


async def merge_list_items(s, user, args):
    ids = args.get("item_ids") or []
    content = str(args.get("content") or "").strip()
    kwargs: dict = {}
    if "list" in args and args.get("list") is not None:
        kwargs["list_name"] = str(args["list"])
    if "due" in args and args.get("due") is not None:
        kwargs["due"] = str(args["due"])
    try:
        keep, removed = await records.merge_items(s, user, ids, content=content, **kwargs)
    except ValueError as e:
        raise ToolError(str(e)) from None
    removed_names = [r.content for r in removed]
    out = {
        "ok": True,
        "kept": {
            "id": keep.id, "list": keep.list_name, "content": keep.content,
            "due": records.due_text(keep.due, user.timezone) or "不定哪天",
        },
        "merged_count": len(removed) + 1,
        "removed": removed_names,
    }
    return out, _list_action(keep.list_name, merged={"kept": keep.content, "removed": removed_names})


async def check_list_items(s, user, args):
    hits = await records.find_items(
        s, user, args.get("list"), _items_list(args.get("items")), item_ids=args.get("item_ids"),
    )
    if not hits:
        raise ToolError("清单里没找到这些")
    for i in hits:
        i.done, i.done_at = True, utcnow()
    await s.flush()
    name = hits[0].list_name
    return {"ok": True, "done": [i.content for i in hits]}, _list_action(
        name, done=[i.content for i in hits], done_ids=[i.id for i in hits])


async def remove_list_items(s, user, args):
    hits = await records.find_items(
        s, user, args.get("list"), _items_list(args.get("items")), open_only=False,
        item_ids=args.get("item_ids"),
    )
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
        "lists": [{"name": g["name"], "open": [f"[l{i['id']}] {i['content']}" + (f"（{i['due_text']}）" if i["due_text"] else "")
                                               for i in g["items"] if not i["done"]],
                   "done_recently": [f"[l{i['id']}] {i['content']}" for i in g["items"] if i["done"]]} for g in groups],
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
    from .tools import parse_id

    eid = parse_id(args.get("expense_id"), "e")
    e = await s.get(Expense, eid) if eid is not None else None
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
    from .tools import can_propose, validate_reminder_text

    items = []
    for a in args.get("actions") or []:
        tool = (a or {}).get("tool")
        if not can_propose(tool):
            raise ToolError(f"{tool} 不能放进确认卡片")
        if not isinstance(a.get("args"), dict):
            raise ToolError("每一项都要有 args 对象")
        targs = a["args"]
        if tool == "create_reminder":
            validate_reminder_text(
                str(targs.get("title") or "").strip(),
                str(targs.get("note") or "").strip(),
                one_time=not bool(targs.get("repeat")),
                kind=str(targs.get("kind") or "notify"),
            )
        elif tool == "update_reminder" and (targs.get("title") is not None or targs.get("note") is not None):
            rem = None
            try:
                if targs.get("reminder_id") is not None:
                    rem = await s.get(Reminder, int(targs["reminder_id"]))
                    if rem is not None and rem.user_id != user.id:
                        rem = None
            except (TypeError, ValueError):
                rem = None
            title = str(targs["title"]).strip() if targs.get("title") is not None else (rem.title if rem else "")
            note = str(targs["note"]).strip() if targs.get("note") is not None else (rem.note if rem else "")
            one_time = not bool(targs.get("repeat")) if (targs.get("at") or targs.get("repeat")) else (rem.repeat is None if rem else True)
            kind = rem.kind if rem else "notify"
            validate_reminder_text(title, note, one_time=one_time, kind=kind)
        items.append({"tool": tool, "args": targs, "label": (a.get("label") or tool)[:80]})
    if not items:
        raise ToolError("没有要办的事")
    p = Proposal(user_id=user.id, summary=(args.get("summary") or "要我办这些吗？")[:300], items=items[:8])
    s.add(p)
    await s.flush()
    return {"ok": True, "proposal_id": p.id,
            "hint": "卡片已发出，等用户点头。服务号里请用户回「好」或「不用」，也可以只办其中几项"}, {
        "type": "proposal_created", "proposal": proposals.proposal_out(p, user.timezone)}


async def decide_proposal(s, user, args):
    from .tools import parse_id

    pid = parse_id(args.get("proposal_id"), "p")
    p = await s.get(Proposal, pid) if pid is not None else None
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
    "update_list_item": update_list_item,
    "merge_list_items": merge_list_items,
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
