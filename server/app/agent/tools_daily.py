"""第十二批：步数、日记、关注的话题、交给手机去办（拨号、导航、复制、存通讯录）。"""

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..services import journal, topics, werun
from .tools import ToolError, _fn

TOOLS = [
    _fn("steps_stats", "看用户微信运动的步数：今天、最近 7 天、平均、连续达标几天。用户问走了多少步、运动得怎么样时用。", {}, []),
    _fn(
        "journal_save",
        "把用户说的今天的事、心情记进日记（一天一篇，再说就接在后面）。晚间复盘时用户回答「今天怎么样」，"
        "或者用户主动说「记一下今天……」「今天好累」时用。text 用用户的口吻整理成几句话，别加评论。",
        {
            "text": {"type": "string", "description": "今天的事，用户口吻，几句话"},
            "mood": {"type": "integer", "minimum": 1, "maximum": 5,
                     "description": "心情 1 很差 2 不太好 3 一般 4 不错 5 很好；看不出来就不填"},
            "highlights": {"type": "array", "items": {"type": "string"}, "description": "今天的要点，每条 15 字以内，最多 3 条"},
            "day": {"type": "string", "description": "YYYY-MM-DD；说的是昨天的事才填，默认今天"},
        },
        ["text"],
    ),
    _fn("journal_read", "看用户最近的日记和心情。用户问「我这周心情怎么样」「上周三我干嘛了」时用。", {
        "days": {"type": "integer", "minimum": 1, "maximum": 31, "description": "最近几天，默认 7"},
    }, []),
    _fn(
        "topic_follow",
        "关注一个话题：以后每天早上搜一次，挑几条新的放进早报。用户说「每天告诉我 xx 的新闻」「帮我留意 xx 的动态」时用。"
        "只需要满足某个条件才通知的（降到多少钱、出结果了）用 create_watch。",
        {
            "title": {"type": "string", "description": "话题名，10 字以内，如「AI 圈新闻」"},
            "query": {"type": "string", "description": "搜索用的关键词，空格分开，比 title 具体"},
        },
        ["title"],
    ),
    _fn("topic_list", "看用户关注了哪些话题、最近一次查到了什么。", {}, []),
    _fn("topic_unfollow", "取消关注一个话题。", {"topic_id": {"type": "integer"}}, ["topic_id"]),
    _fn(
        "handoff",
        "把要用户自己在手机上点一下的事交给手机：给某人打电话（call）、导航去某地（navigate）、复制一段文字（copy，如取件码、地址）、"
        "把号码存进通讯录（contact）、打开别的小程序去办（mini_program：打车、点外卖、买火车票、交电费……，app 填小程序名，"
        "text 填要带过去的目的地或户号）。聊天里会出一个按钮，用户点了才执行，付款在对方小程序里，你不经手。"
        "给某个记过的人打电话或去 TA 家时填 person_id，电话和地址从记录里取。",
        {
            "kind": {"type": "string", "enum": ["call", "navigate", "copy", "contact", "mini_program"]},
            "app": {"type": "string", "description": "kind=mini_program：小程序名或简称，如「滴滴」「美团外卖」「12306」"},
            "label": {"type": "string", "description": "按钮上方的说明，如「给妈妈打电话」"},
            "person_id": {"type": "integer"},
            "phone": {"type": "string"},
            "name": {"type": "string", "description": "人名或地点名"},
            "address": {"type": "string"},
            "text": {"type": "string", "description": "kind=copy 时要复制的内容"},
        },
        ["kind", "label"],
    ),
]

READONLY = {"steps_stats", "journal_read", "topic_list", "handoff"}


async def steps_stats(s: AsyncSession, user: User, args: dict):
    if not user.werun:
        return {"ok": True, "hint": "用户还没接上微信运动；请他在小程序「我的 → 更多偏好设置」里打开「同步微信运动」"}, None
    out = await werun.steps_out(s, user)
    return {"ok": True, **out, "note": "步数只在用户打开小程序时同步，synced_at_text 是上次同步的时间"}, None


async def journal_save(s: AsyncSession, user: User, args: dict):
    try:
        e, created, prev = await journal.save_from_chat(s, user, text=args.get("text") or "", mood=args.get("mood"),
                                                         highlights=args.get("highlights"), day=args.get("day"))
    except ValueError as ex:
        raise ToolError(str(ex)) from None
    out = journal.entry_out(e, user.timezone)
    return {"ok": True, "day": e.day, "mood": journal.MOODS.get(e.mood, "没记")}, {
        "type": "journal_saved", "entry": out, "created": created, "_previous": prev}


async def journal_read(s: AsyncSession, user: User, args: dict):
    from datetime import timedelta

    from ..timeutil import now_local

    n = max(1, min(31, int(args.get("days") or 7)))
    today = now_local(user.timezone).date()
    rows = await journal.moods(s, user, (today - timedelta(days=n - 1)).isoformat(), today.isoformat())
    items = [{"day": d, "mood": journal.MOODS.get(e.mood, ""), "text": (e.text or "")[:300], "highlights": e.highlights or []}
             for d, e in sorted(rows.items())]
    return {"ok": True, "items": items, "hint": "" if items else "这几天还没写日记"}, None


async def topic_follow(s: AsyncSession, user: User, args: dict):
    try:
        t = await topics.create(s, user, args.get("title") or "", args.get("query") or "")
    except ValueError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, "topic_id": t.id, "hint": "告诉用户以后每天早报里会有；想马上看就去「关注的话题」页点「现在查一次」"}, {
        "type": "topic_followed", "topic": topics.topic_out(t, user.timezone)}


async def topic_list(s: AsyncSession, user: User, args: dict):
    rows = await topics.list_for(s, user)
    return {"ok": True, "items": [{"id": t.id, "title": t.title, "query": t.query, "enabled": t.enabled,
                                   "latest": (t.latest or {}).get("items") or []} for t in rows]}, None


async def topic_unfollow(s: AsyncSession, user: User, args: dict):
    try:
        t = await topics.get_own(s, user, args.get("topic_id"))
    except LookupError as e:
        raise ToolError(str(e)) from None
    out = topics.topic_out(t, user.timezone)
    await s.delete(t)
    await s.flush()
    return {"ok": True}, {"type": "topic_unfollowed", "topic": out}


async def handoff(s: AsyncSession, user: User, args: dict):
    from ..services import people
    from . import info

    kind = args.get("kind")
    if kind not in ("call", "navigate", "copy", "contact", "mini_program"):
        raise ToolError("kind 只能是 call、navigate、copy、contact、mini_program")
    if kind == "mini_program":
        from ..services import miniapps

        p = miniapps.find(str(args.get("app") or ""))
        if p is None:
            have = miniapps.menu()
            raise ToolError(f"跳不了「{args.get('app', '')}」" + (f"。能跳的：{have}" if have else "。还没配置能跳的小程序") +
                            "；告诉用户去微信里搜这个小程序")
        return {"ok": True, "hint": f"按钮已经发了：先把要带的内容复制好，再打开「{p['name']}」，到那边粘贴"}, {
            "type": "handoff", "kind": "mini_program", "label": str(args.get("label") or "")[:40], "name": p["name"],
            "app_id": p["app_id"], "path": p.get("path") or "", "text": str(args.get("text") or "").strip()[:200],
            "phone": "", "address": "", "lat": None, "lon": None}
    out = {"type": "handoff", "kind": kind, "label": str(args.get("label") or "")[:40], "phone": "", "name": "",
           "address": "", "lat": None, "lon": None, "text": ""}
    if args.get("person_id"):
        try:
            p = await people.get_own(s, user, args["person_id"])
        except LookupError as e:
            raise ToolError(str(e)) from None
        out.update(name=p.name, phone=p.phone or "", address=p.address or "", lat=p.lat, lon=p.lon)
    if args.get("phone"):
        try:
            out["phone"] = people.clean_phone(args["phone"])
        except ValueError as e:
            raise ToolError(str(e)) from None
    for k in ("name", "address", "text"):
        if args.get(k):
            v = str(args[k]).strip()[:500 if k == "text" else 200]
            if k == "address" and v != out["address"]:
                out["lat"] = out["lon"] = None  # 换了地址（比如去 TA 公司而不是 TA 家），坐标要重新查
            out[k] = v
    if kind in ("call", "contact") and not out["phone"]:
        raise ToolError("没有电话号码：问用户要，或者先用 person_save 记在 TA 名下")
    if kind == "navigate":
        if not out["address"]:
            raise ToolError("没有地址")
        if out["lat"] is None:
            loc = await info.geocode_address(out["address"], user.city or "")
            if loc:
                out["lat"], out["lon"] = loc
    if kind == "copy" and not out["text"]:
        raise ToolError("要复制什么？")
    hint = "按钮已经发给用户了，用户点了才会拨号/导航，回复一句就行"
    if kind == "navigate" and out["lat"] is None:
        hint = "没查到坐标（服务端没配地图服务或地址不清楚），卡片上只能复制地址"
    return {"ok": True, "hint": hint}, out


EXECUTORS = {
    "steps_stats": steps_stats, "journal_save": journal_save, "journal_read": journal_read,
    "topic_follow": topic_follow, "topic_list": topic_list, "topic_unfollow": topic_unfollow, "handoff": handoff,
}
