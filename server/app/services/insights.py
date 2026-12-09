"""回顾：本周或本月的花费走势、分类、习惯打卡、目标推进、提醒完成、它替你做了多少事。全部由代码统计，不花模型。"""

from collections import Counter
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Activity, Expense, Goal, GoalStep, Habit, HabitCheckin, Occurrence, Person, SavedItem, User
from ..timeutil import WEEKDAY_CN, local_to_utc, now_local, to_local

ACTIVITY_LABELS = {
    "reminder_created": "设提醒", "followup_scheduled": "约跟进", "watch_created": "帮你盯着", "memory_saved": "记住的事",
    "list_added": "记清单", "list_done": "勾清单", "expense_added": "记账", "habit_checked": "打卡",
    "doc_created": "写文档", "doc_updated": "改文档", "item_saved": "收藏", "person_created": "记人",
    "person_saved": "记人", "goal_created": "定目标", "goal_updated": "推进目标", "space_created": "搭页面",
    "space_updated": "改页面", "task_started": "后台查资料", "email_sent": "发邮件", "image_created": "做图",
    "bill_created": "记固定支出", "invite_created": "帮家人设提醒",
}


def _range(user: User, rng: str) -> tuple[date, date, date, date]:
    """返回 (本期开始, 本期结束[不含], 上期开始, 上期结束)，都是用户当地的日期。"""
    today = now_local(user.timezone).date()
    if rng == "month":
        start = today.replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
        prev_end = start
        prev_start = (start - timedelta(days=1)).replace(day=1)
    else:
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=7)
        prev_start, prev_end = start - timedelta(days=7), start
    return start, end, prev_start, prev_end


def _utc(user: User, d: date) -> datetime:
    return local_to_utc(datetime(d.year, d.month, d.day), user.timezone)


async def build(s: AsyncSession, user: User, rng: str = "week") -> dict:
    tz = user.timezone
    rng = "month" if rng == "month" else "week"
    start, end, pstart, pend = _range(user, rng)
    a, b = _utc(user, start), _utc(user, end)
    today = now_local(tz).date()

    # 花费
    exps = (await s.execute(select(Expense).where(Expense.user_id == user.id, Expense.spent_at >= a, Expense.spent_at < b))).scalars().all()
    # 本期还没过完时，上期只取同样的天数来比（11 月 3 日不该拿 3 天去比上个月一整月）
    elapsed = (min(end, today + timedelta(days=1)) - start).days
    pend_cmp = min(pend, pstart + timedelta(days=elapsed))
    prev_total = (await s.execute(select(func.coalesce(func.sum(Expense.amount_cents), 0)).where(
        Expense.user_id == user.id, Expense.spent_at >= _utc(user, pstart), Expense.spent_at < _utc(user, pend_cmp)))).scalar_one()
    by_day: dict[date, int] = {}
    by_cat: Counter = Counter()
    for e in exps:
        by_day[to_local(e.spent_at, tz).date()] = by_day.get(to_local(e.spent_at, tz).date(), 0) + e.amount_cents
        by_cat[e.category] += e.amount_cents
    total = sum(by_cat.values())
    days = []
    d = start
    while d < end:
        label = WEEKDAY_CN[d.weekday()] if rng == "week" else str(d.day)
        days.append({"day": d.isoformat(), "label": label, "total": round(by_day.get(d, 0) / 100, 2), "future": d > today})
        d += timedelta(days=1)
    spending = {
        "total": round(total / 100, 2), "prev_total": round((prev_total or 0) / 100, 2), "by_day": days,
        "by_category": [{"category": c, "total": round(v / 100, 2), "pct": round(v * 100 / total) if total else 0}
                        for c, v in by_cat.most_common()],
    }

    # 习惯：最近 28 天
    habits_out = []
    hstart = today - timedelta(days=27)
    for h in (await s.execute(select(Habit).where(Habit.user_id == user.id, Habit.archived.is_(False)))).scalars().all():
        done_days = set((await s.execute(select(HabitCheckin.day).where(
            HabitCheckin.habit_id == h.id, HabitCheckin.day >= hstart.isoformat()))).scalars().all())
        cells = [{"day": (hstart + timedelta(days=i)).isoformat(), "done": (hstart + timedelta(days=i)).isoformat() in done_days}
                 for i in range(28)]
        habits_out.append({"id": h.id, "name": h.name, "days": cells, "rate": round(len(done_days) * 100 / 28)})

    # 目标：这段时间勾掉几步
    goals_out = []
    for g in (await s.execute(select(Goal).where(Goal.user_id == user.id, Goal.status == "active"))).scalars().all():
        steps = (await s.execute(select(GoalStep).where(GoalStep.goal_id == g.id))).scalars().all()
        done = sum(1 for st in steps if st.done)
        moved = sum(1 for st in steps if st.done and st.done_at and a <= st.done_at < b)
        goals_out.append({"id": g.id, "title": g.title, "done": done, "total": len(steps),
                          "pct": round(done * 100 / len(steps)) if steps else 0, "moved": moved})

    # 提醒
    occ = Counter((await s.execute(select(Occurrence.status).where(
        Occurrence.user_id == user.id, Occurrence.scheduled_at >= a, Occurrence.scheduled_at < b))).scalars().all())
    done_n, missed_n = occ.get("done", 0), occ.get("missed", 0) + occ.get("undelivered", 0)
    reminders = {"done": done_n, "missed": missed_n,
                 "on_time_rate": round(done_n * 100 / (done_n + missed_n)) if (done_n + missed_n) else None}

    # 它替你做的
    kinds = Counter((await s.execute(select(Activity.kind).where(
        Activity.user_id == user.id, Activity.created_at >= a, Activity.created_at < b))).scalars().all())
    by_kind = Counter()
    for k, n in kinds.items():
        by_kind[ACTIVITY_LABELS.get(k, "其他")] += n
    agent = {"total": sum(kinds.values()), "by_kind": [{"label": k, "count": n} for k, n in by_kind.most_common(6)]}

    # 收藏和人
    saved_rows = (await s.execute(select(SavedItem.tags).where(
        SavedItem.user_id == user.id, SavedItem.created_at >= a, SavedItem.created_at < b))).scalars().all()
    tag_count = Counter(t for tags in saved_rows for t in (tags or []))
    contacted = (await s.execute(select(func.count()).select_from(Person).where(
        Person.user_id == user.id, Person.last_contact_at >= a, Person.last_contact_at < b))).scalar_one()
    from . import people

    upcoming = len(await people.upcoming(s, user, within_days=30, limit=20))

    # 一句话
    bits = []
    if total or prev_total:
        if prev_total:
            diff = round((total - prev_total) * 100 / prev_total)
            word = "多" if diff > 0 else "少"
            bits.append(f"{'这周' if rng == 'week' else '这个月'}花了 {total / 100:,.0f} 元，比{'上周' if rng == 'week' else '上个月'}同期{word} {abs(diff)}%")
        else:
            bits.append(f"{'这周' if rng == 'week' else '这个月'}花了 {total / 100:,.0f} 元")
    best = max(habits_out, key=lambda h: h["rate"], default=None)
    if best and best["rate"] >= 50:
        bits.append(f"{best['name']}最近 4 周打卡 {best['rate']}%")
    if agent["total"]:
        bits.append(f"它替你办了 {agent['total']} 件事")
    label = f"{start.month}月{start.day}日 – {(end - timedelta(days=1)).month}月{(end - timedelta(days=1)).day}日"
    # 步数和心情：按这段时间每天一格（还没到的日子不出）
    from . import journal, werun

    days_list = [start + timedelta(days=i) for i in range((min(end, today + timedelta(days=1)) - start).days)]
    steps_out = moods_out = None
    if user.werun and days_list:
        got = await werun.days(s, user, days_list[0].isoformat(), days_list[-1].isoformat())
        goal = user.step_goal or 0
        cells = [{"day": d.isoformat(), "label": WEEKDAY_CN[d.weekday()] if rng == "week" else str(d.day),
                  "steps": got.get(d.isoformat()), "hit": bool(goal and got.get(d.isoformat(), 0) >= goal)} for d in days_list]
        known = [c["steps"] for c in cells if c["steps"] is not None]
        if known:
            steps_out = {"avg": round(sum(known) / len(known)), "goal": goal, "hit_days": sum(c["hit"] for c in cells),
                         "days": cells}
            bits.append(f"平均每天走 {steps_out['avg']} 步")
    if days_list:
        entries = await journal.moods(s, user, days_list[0].isoformat(), days_list[-1].isoformat())
        if entries:
            cells = [{"day": d.isoformat(), "label": WEEKDAY_CN[d.weekday()] if rng == "week" else str(d.day),
                      "mood": (entries.get(d.isoformat()).mood if entries.get(d.isoformat()) else None)} for d in days_list]
            vals = [c["mood"] for c in cells if c["mood"]]
            tops = Counter(h for e in entries.values() for h in (e.highlights or []))
            moods_out = {"avg": round(sum(vals) / len(vals), 1) if vals else None, "days": cells,
                         "top": [h for h, _ in tops.most_common(3)]}
    return {
        "range": rng, "label": label, "highlight": "；".join(bits[:3]) + ("。" if bits else "这段时间还没什么记录。"),
        "steps": steps_out, "moods": moods_out,
        "spending": spending, "habits": habits_out, "goals": goals_out, "reminders": reminders, "agent": agent,
        "saved": {"count": len(saved_rows), "top_tags": [t for t, _ in tag_count.most_common(4)]},
        "people": {"contacted": contacted, "upcoming": upcoming},
        "focus": await _focus(s, user, a, b),
    }


async def _focus(s: AsyncSession, user: User, a: datetime, b: datetime) -> dict:
    from . import focus

    minutes, count = await focus.minutes_between(s, user, a, b)
    return {"minutes": minutes, "count": count}


async def heatmap(s: AsyncSession, user: User, month: str | None = None) -> dict:
    """一个月里每天做完了几件：确认的提醒、勾掉的清单项、打卡、完成的专注，加在一起。"""
    from ..models import FocusSession, ListItem
    from . import focus

    await focus.sweep(s, user)
    tz = user.timezone
    today = now_local(tz).date()
    if month:
        y, m = (int(x) for x in month.split("-"))
        first = date(y, m, 1)
    else:
        first = today.replace(day=1)
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    a, b = _utc(user, first), _utc(user, nxt)
    count: Counter = Counter()
    for (t,) in (await s.execute(select(Occurrence.confirmed_at).where(
            Occurrence.user_id == user.id, Occurrence.status == "confirmed",
            Occurrence.confirmed_at >= a, Occurrence.confirmed_at < b))).all():
        count[to_local(t, tz).date()] += 1
    for (t,) in (await s.execute(select(ListItem.done_at).where(
            ListItem.user_id == user.id, ListItem.done.is_(True), ListItem.done_at >= a, ListItem.done_at < b))).all():
        count[to_local(t, tz).date()] += 1
    for (t,) in (await s.execute(select(FocusSession.ended_at).where(
            FocusSession.user_id == user.id, FocusSession.status == "done",
            FocusSession.ended_at >= a, FocusSession.ended_at < b))).all():
        count[to_local(t, tz).date()] += 1
    for (d,) in (await s.execute(select(HabitCheckin.day).where(
            HabitCheckin.user_id == user.id, HabitCheckin.day >= first.isoformat(), HabitCheckin.day < nxt.isoformat()))).all():
        count[date.fromisoformat(d)] += 1
    days = []
    d = first
    while d < nxt:
        days.append({"day": d.isoformat(), "count": count.get(d, 0), "future": d > today})
        d += timedelta(days=1)
    prev = (first - timedelta(days=1)).replace(day=1)
    return {
        "month": f"{first.year}-{first.month:02d}",
        "label": f"{first.year}年{first.month}月",
        "first_weekday": first.weekday(),  # 0 = 周一
        "days": days,
        "total": sum(x["count"] for x in days),
        "max": max([x["count"] for x in days] or [0]),
        "active_days": sum(1 for x in days if x["count"]),
        "prev": f"{prev.year}-{prev.month:02d}",
        "next": f"{nxt.year}-{nxt.month:02d}" if nxt <= today.replace(day=1) else None,
    }
