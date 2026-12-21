"""晚间小结（替代原来只问一句的晚间复盘）：

- 今天要做的完成了几件、还剩哪些，按用户自己的分组列（不压成 1、2、3）；
- 接下来 7 天还有几件，最近的三件和明天第一件；
- 14 天内快到的截止，写还有几天；7 天内身边人的生日纪念日；3 天内到期的固定支出；今天和这个月花了多少；
- 一两句判断：今天剩得多、明天又满，就建议把几件挪到空一点的日子，并出一张确认卡片，回「好」就挪；
- 最后问一句今天过得怎么样（用户说了就记进日记，见 journal.asked_tonight）。

只有三种行带图标（ICON）：做完的、没做的、接下来的日程，一眼分得清；截止、生日、要付的钱、花销是普通文字，
不是每行都放图标（用户说「不用全是图标」）。模型写的开场和建议不加表情。

数字和列表由代码直接从数据里取，模型只写开场、判断和挪到哪天，免得编出没有的事。
"""

import json
import logging
import re
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ListItem, Proposal, Reminder, User
from ..timeutil import WEEKDAY_CN, human_time, local_to_utc, now_local
from . import money, people, records

log = logging.getLogger(__name__)

ASK_DEFAULT = "今天过得怎么样？随便说两句，我帮你记进日记。"
ICON = {"done": "✅", "todo": "⬜", "remind": "⏰"}
MAX_MOVES = 4

PROMPT = """你是用户的私人助理「{name}」，现在是晚上，要给用户发今天的小结。下面的清单和日程已经由程序列好了，你只写三样，输出一个 JSON：
{{"open": "开场一句，20 字以内，带上今天的一件具体的事（办成了什么、还剩多少）",
  "advice": "一两句判断和建议，60 字以内：今天剩得多或明天很满时，说清楚为什么、建议怎么排；不忙就空字符串",
  "move": [{{"item": "要挪的清单项，原话照抄", "list": "它所在的组", "to": "YYYY-MM-DD"}}],
  "ask": "问今天过得怎么样的一句，30 字以内"}}

规则：
- {title_rule}
- 只在今天没做完的还有 4 件以上，或者明天已经有 3 件以上时才建议挪；挪的只能是下面「今天还没做」里的，最多 {max_moves} 件，挪到之后 7 天里事少的日子（看每天件数），不挪到今天。
- 有快到的生日纪念日，advice 里可以顺口问一句要不要帮着想礼物、写祝福；花销超预算了提一句。
- 不忙、也没有这些就 move 为空数组、advice 为空。不说教，不加表情，像熟人发微信。

今天要做（✓ 已做，· 没做，按用户自己的分组）：
{today}

之后 7 天每天还有几件要做的：{week}

明天和之后的提醒：
{upcoming}

快到的截止：
{deadlines}

快到的日子（生日纪念日）和要付的钱：
{dates}

今天别的情况：
{facts}
"""


def _day_text(d: date, today: date) -> str:
    if d == today + timedelta(days=1):
        return "明天"
    if d == today + timedelta(days=2):
        return "后天"
    return f"{d.month}月{d.day}日（周{WEEKDAY_CN[d.weekday()]}）"


def _parse(raw: str) -> dict:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return {}
    try:
        out = json.loads(m.group(0))
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


async def compose(s: AsyncSession, user: User, *, ask: bool, facts: list[str], name: str,
                  create_proposal: bool = True) -> tuple[str, list[dict]]:
    """返回（要发的文字, 要附的 action）。今天、之后都没什么事时只返回问话（ask=False 时返回空）。"""
    from ..agent import llm
    from . import usage

    tz = user.timezone
    now_l = now_local(tz)
    today = now_l.date()
    groups = await records.todo_day(s, user)
    total = sum(len(g["items"]) for g in groups)
    done = sum(1 for g in groups for i in g["items"] if i["done"])
    remaining = [(g["name"], i) for g in groups for i in g["items"] if not i["done"]]

    # 明天起 7 天内的提醒
    start = local_to_utc(now_l.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None) + timedelta(days=1), tz)
    rems = (await s.execute(
        select(Reminder).where(Reminder.user_id == user.id, Reminder.status == "active",
                               Reminder.kind.in_(("notify", "agent", "followup", "habit")),
                               Reminder.next_fire_at >= start, Reminder.next_fire_at < start + timedelta(days=7))
        .order_by(Reminder.next_fire_at).limit(20)
    )).scalars().all()
    week = await records.week_counts(s, user, days=8)
    week_line = "，".join(f"{_day_text(date.fromisoformat(w['day']), today)} {w['count']} 件"
                         for w in week[1:]) or "（没有）"
    # 3 到 14 天后到期、还没做的清单项：写还有几天
    cond, _ = await records._visible(s, user)
    soon = (await s.execute(
        select(ListItem).where(cond, ListItem.done.is_(False),
                               ListItem.due >= (today + timedelta(days=3)).isoformat(),
                               ListItem.due <= (today + timedelta(days=14)).isoformat())
        .order_by(ListItem.due).limit(2)
    )).scalars().all()

    # 7 天内身边人的生日纪念日、3 天内到期的固定支出、今天和这个月的花销
    dates = await people.upcoming(s, user, within_days=7, limit=2)
    bills_due = [o for o in (money.bill_out(b, user) for b in await money.bills(s, user)) if 0 <= o["days_left"] <= 3][:2]
    spent = await money.month_spent(s, user)
    month_total = spent.get(money.TOTAL, 0) / 100
    today_spent = 0.0
    for f in facts:
        m = re.match(r"今天记的花销一共 ([\d.]+) 元", f)
        if m:
            today_spent = float(m.group(1))
    budget = next((money.budget_out(b, spent) for b in await money.budgets(s, user) if b.category == money.TOTAL), None)

    ask_default = f"{user.user_title}，{ASK_DEFAULT}" if user.user_title else ASK_DEFAULT
    if not total and not rems and not soon and not dates and not bills_due:
        return (ask_default if ask else ""), []

    # ---------- 程序列的部分 ----------
    lines = []
    if total:
        lines.append(f"今天要做：完成 {done}/{total}")
        shown = 0
        for g in groups:
            if shown >= 10:
                break
            items = sorted(g["items"], key=lambda i: i["done"])[: 10 - shown]
            lines.append(f"【{g['name']}】")
            for i in items:
                late = f"（{i['due_text']}）" if (not i["done"] and i.get("due_text", "").startswith("已过")) else ""
                lines.append(f"{ICON['done'] if i['done'] else ICON['todo']} {i['content']}{late}")
            shown += len(items)
        if total > shown:
            lines.append(f"……还有 {total - shown} 件")
    if rems:
        lines.append("")
        lines.append(f"接下来 7 天有 {len(rems)} 个提醒，最近的：")
        for r in rems[:3]:
            lines.append(f"{ICON['remind']} {human_time(r.next_fire_at, tz)} {r.title}")
    for it in soon:
        d = date.fromisoformat(it.due)
        lines.append(f"还有 {(d - today).days} 天：{it.content}（{d.month}月{d.day}日）")
    date_lines = []
    for p, o in dates:
        when = "就是今天" if o["days_left"] == 0 else ("就是明天" if o["days_left"] == 1 else f"还有 {o['days_left']} 天")
        date_lines.append(f"{p.name}的{o['label']}{when}，{o['next_text']}" + ("（农历）" if o.get("lunar") else ""))
    for b in bills_due:
        date_lines.append(f"{b['name']} {b['amount']:g} 元，{b['next_due_text']}要付" + ("（自动续费）" if b["auto_renew"] else ""))
    lines += date_lines
    if month_total:
        line = (f"今天记了 {today_spent:g} 元，" if today_spent else "") + f"这个月 {month_total:g} 元"
        if budget:
            line += f"（总预算用了 {budget['pct']}%）"
        lines.append(line)

    # ---------- 模型写的部分 ----------
    today_text = "\n".join(f"【{g['name']}】" + "；".join(("✓ " if i["done"] else "· ") + i["content"] for i in g["items"])
                           for g in groups) or "（今天没排事）"
    upcoming_text = "\n".join(f"- {human_time(r.next_fire_at, tz)} {r.title}" for r in rems[:8]) or "（没有）"
    deadline_text = "\n".join(f"- {it.content}：{it.due}" for it in soon) or "（没有）"
    dates_text = "\n".join(f"- {x}" for x in date_lines) or "（没有）"
    title_rule = (
        f"称呼用户「{user.user_title}」，在 open 里自然叫一次即可（如「{user.user_title}，今天……」），不要每句都叫。"
        if user.user_title else "不额外加称呼。"
    )
    out: dict = {}
    if not await usage.over_limit(s, user, 0.9):
        try:
            raw = await llm.complete([{"role": "user", "content": PROMPT.format(
                name=name, title_rule=title_rule, max_moves=MAX_MOVES, today=today_text, week=week_line,
                upcoming=upcoming_text, deadlines=deadline_text, dates=dates_text,
                facts="\n".join(f"- {f}" for f in facts) or "（没什么）")}],
                model=llm.cheap_model())
            await usage.add(s, user, 1)
            await s.commit()
            out = _parse(raw)
        except Exception as e:  # noqa: BLE001  模型出错就只发程序列的部分
            log.warning("用户 %s 晚间小结没写成：%s", user.id, e.__class__.__name__)

    opening = str(out.get("open") or "").strip()[:40]
    advice = str(out.get("advice") or "").strip()[:120]
    ask_line = str(out.get("ask") or "").strip()[:40] if ask else ""
    if ask and not (4 <= len(ask_line) <= 40):
        ask_line = ask_default

    # 挪日程：只认「今天还没做」里原样有的、挪到之后 7 天的
    by_text = {(g, i["content"]): i for g, i in remaining}
    moves = []
    for m in out.get("move") or []:
        if not isinstance(m, dict) or len(moves) >= MAX_MOVES:
            continue
        key = (str(m.get("list") or ""), str(m.get("item") or ""))
        if key not in by_text:
            key = next(((g, c) for (g, c) in by_text if c == key[1]), None)
        try:
            to = date.fromisoformat(str(m.get("to") or ""))
        except ValueError:
            continue
        if key and today < to <= today + timedelta(days=7) and key not in [x[0] for x in moves]:
            moves.append((key, to))

    actions = []
    if moves:
        items = [{"tool": "set_list_items_due", "label": f"挪到{_day_text(to, today)}：{c}",
                  "args": {"items": [c], "list": g, "due": to.isoformat()}} for (g, c), to in moves]
        summary = f"把 {len(items)} 件挪到后面几天？"
        if create_proposal:
            p = Proposal(user_id=user.id, summary=summary, items=items)
            s.add(p)
            await s.flush()
            from . import proposals

            actions.append({"type": "proposal_created", "proposal": proposals.proposal_out(p, tz)})
        else:
            actions.append({"type": "_proposal_spec", "summary": summary, "items": items})
        days = "、".join(sorted({_day_text(to, today) for _, to in moves}))
        advice = (advice + "\n" if advice else "") + f"要挪的话回「好」，我就把这 {len(items)} 件挪到{days}。"

    text = "\n".join(x for x in ([opening] if opening else []) + lines)
    if advice:
        text += "\n\n" + advice
    if ask_line:
        text += "\n\n" + ask_line
    return text.strip(), actions
