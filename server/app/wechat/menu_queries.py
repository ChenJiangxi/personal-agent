"""服务号菜单「查一查」：点一下就回一条文字，不调模型、不算今天的条数。
点菜单后 1 分钟内能发 3 条客服消息，不占 48 小时窗口（callback._send_now）。"""

from ..models import User
from ..reminders import delivery
from ..services import money, people, records
from ..timeutil import now_local

WEEKDAY = "一二三四五六日"


def _with_link(body: str, link: str) -> str:
    """正文太长时截断，链接始终完整地放在最后（不能把链接的标签截断）。"""
    joined = f"{body}\n{link}"
    if len(joined) <= delivery.OA_TEXT_LIMIT and len(joined.encode("utf-8")) <= delivery.OA_BYTE_LIMIT:
        return joined
    return delivery.fit_oa(body, link)


async def todo_text(s, user: User) -> str:
    """今天要做：按用户自己的分组。"""
    groups = [g for g in await records.todo_day(s, user) if any(not i["done"] for i in g["items"])]
    more = delivery.mp_link("打开「今天」", "pages/board/index")
    if not groups:
        return f"今天还没排要做的事。在这里说一句「明天要做……」，我就按你的分组排上。{more}"
    lines = ["今天要做："]
    for g in groups:
        lines.append(f"{g['name']}：")
        for i in g["items"]:
            if i["done"]:
                continue
            late = f"（{i['due_text']}）" if i["due_text"].startswith("已过") else ""
            lines.append(f"· {i['content']}{late}")
    lines.append("做完回我一句，或者在小程序里勾掉：")
    return _with_link("\n".join(lines), more)


async def briefing_text(s, user: User) -> str:
    """早报：今天已经生成过就带上它的开场白，其余现查现拼（天气、安排、要做的、钱、快到的日子）。"""
    from ..services import briefing

    local = now_local(user.timezone)
    lines = [f"{local.month}月{local.day}日 周{WEEKDAY[local.weekday()]}"]
    b = await briefing.today(s, user)
    if b is not None and b.intro:
        lines.append(b.intro)
    try:
        w = await briefing._weather(user)
    except Exception:  # noqa: BLE001  天气查不到就不写
        w = None
    if w:
        lines.append(f"天气：{w['city']} {w['text']}，{w['low']}–{w['high']}°，降雨 {w['rain_chance']}%")
    sched = await briefing._schedule(s, user)
    if sched:
        lines.append("安排：" + "；".join(f"{x['time']} {x['title']}" for x in sched[:4]))
    todo = [i for g in await records.todo_day(s, user) for i in g["items"] if not i["done"]]
    if todo:
        lines.append(f"要做的：{len(todo)} 件，" + "、".join(i["content"][:12] for i in todo[:3]) + ("等" if len(todo) > 3 else ""))
    ov = await money.overview(s, user)
    due = [x for x in ov["bills"] if x["days_left"] <= 3]
    if due:
        lines.append("快到期：" + "；".join(f"{x['name']} {x['amount']:g} 元 {x['next_due_text']}" for x in due[:3]))
    soon = await people.upcoming(s, user, within_days=7, limit=2)
    if soon:
        lines.append("快到的日子：" + "；".join(f"{p.name}的{o['label']}还有 {o['days_left']} 天" for p, o in soon))
    if len(lines) == 1:
        lines.append("今天没什么要赶的，按自己的节奏来。")
    return _with_link("\n".join(lines), delivery.mp_link("翻翻今天的早报", "pages/briefing/index"))


async def money_text(s, user: User) -> str:
    """这个月的钱：花了多少、预算用了多少、花在哪、快到期的固定支出。"""
    label, start, end = records.month_range(user, None)
    summary = await records.expense_summary(s, user, start, end, with_items=False)
    ov = await money.overview(s, user)
    lines = [f"{label}花了 {summary['total']:g} 元"]
    total = next((b for b in ov["budgets"] if b["category"] == money.TOTAL), None)
    if total:
        left = total["amount"] - total["spent"]
        lines[0] += f"，预算 {total['amount']:g} 元，" + (f"还剩 {left:g} 元" if left >= 0 else f"超了 {-left:g} 元")
    cats = summary.get("by_category") or []
    if cats:
        lines.append("花在：" + "、".join(f"{c['category']} {c['total']:g}" for c in cats[:4]))
    over = [b for b in ov["budgets"] if b["category"] != money.TOTAL and (b["over"] or b["pct"] >= 80)]
    if over:
        lines.append("要留意：" + "、".join(f"{b['category']}用了 {b['pct']}%" for b in over[:3]))
    due = [x for x in ov["bills"] if x["days_left"] <= 7]
    if due:
        lines.append("7 天内要付：" + "；".join(f"{x['name']} {x['amount']:g} 元 {x['next_due_text']}" for x in due[:3]))
    if not summary["total"] and not due:
        lines = [f"{label}还没记账。直接发「午饭 32」「打车 45」就能记，一句话记好几笔也行。"]
    return _with_link("\n".join(lines), delivery.mp_link("打开账本", "pages/money/index"))

