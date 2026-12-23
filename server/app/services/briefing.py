"""早报：每天早上把今天要知道的事做成几页卡片（天气、安排、快到的日子、钱、目标、它想到的），配一句开场白。

数据由代码取好存进 Briefing.slides（当天不变，翻看时不再算）；开场白用便宜模型写一句。

推到微信的那条（push_text，2026-12-13 参考 CATO 改）：清单直接写在消息里，不用点进小程序才看到——
开场白（有空档、有拖了几天的事时，建议在空档里先做哪一件；要下雨提一句带伞）、「今天要做：完成 0/N」、
⏰ 有时间的安排、⬜ 待办（拖了几天的写「已过 N 天」），最多 5 件；三天内的生日纪念日、明天要付的钱各一句。
没有的就不写（不写「习惯 0/0」这种）。发出去的同时存进聊天记录。
"""

import logging
import re
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Briefing, Goal, GoalStep, Reminder, User
from ..timeutil import WEEKDAY_CN, iso_local, local_to_utc, now_local, to_local, utcnow

log = logging.getLogger(__name__)

INTRO_PROMPT = """你是用户的私人助理「{name}」，现在是早上，给用户写早报的开场白：1-2 句、60 字以内，像熟人发微信。
挑今天最要紧的一两件说具体（重要新邮件、时间、人名、天气），别罗列；没什么事就轻松一点。不用问候语开头（前面已经有「{hello}」），不加表情。
- 如果有「重要新邮件」，顺嘴先提最要紧的那封；
- 只有当下面明确列出「拖了几天的」且有「空着的时间」时，才建议在空档先做其中一件并点名事项；若下面没有列出「拖了几天的」，绝对不要编造「拖了几天的那件」；
- 降雨概率 50% 以上，提一句带伞；
- 清单和邮件明细会列在开场白下面，不要再逐条念一遍。

今天的情况：
{facts}
"""


def today_str(user: User) -> str:
    return now_local(user.timezone).strftime("%Y-%m-%d")


def due_now(user: User) -> bool:
    """到了早报时间没有（用户当地时间）。打开小程序时据此决定要不要当场生成。"""
    return user.briefing_enabled and now_local(user.timezone).strftime("%H:%M") >= (user.briefing_time or "07:30")


def in_push_window(user: User) -> bool:
    """后台推送只在早报时间后 2 小时内（免打扰结束得晚就顺延到结束后 2 小时）；过了就不推，免得晚上收到「早报」。"""
    local = now_local(user.timezone)
    hh, mm = (int(x) for x in (user.briefing_time or "07:30").split(":"))
    start = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    qe = user.quiet_end or "08:00"
    qs = user.quiet_start or "23:00"
    bt = user.briefing_time or "07:30"
    in_quiet = (qs <= bt or bt < qe) if qs > qe else (qs <= bt < qe)
    if in_quiet:  # 早报时间落在免打扰里：从免打扰结束算起
        qh, qm = (int(x) for x in qe.split(":"))
        start = local.replace(hour=qh, minute=qm, second=0, microsecond=0)
    return start <= local < start + timedelta(hours=2)


async def _weather(user: User) -> dict | None:
    import asyncio

    from ..agent import info

    if user.lat is None or user.lon is None:
        return None
    try:
        w = await asyncio.wait_for(info.weather(user.lat, user.lon, days=3), 5)
    except Exception:  # noqa: BLE001
        return None
    return info.weather_card(user.city or "", w)


async def _schedule(s: AsyncSession, user: User) -> list[dict]:
    tz = user.timezone
    start = now_local(tz).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    a, b = local_to_utc(start, tz), local_to_utc(start + timedelta(days=1), tz)
    rows = (await s.execute(
        select(Reminder).where(Reminder.user_id == user.id, Reminder.status == "active",
                               Reminder.kind.in_(("notify", "habit", "followup")),
                               Reminder.next_fire_at >= a, Reminder.next_fire_at < b)
        .order_by(Reminder.next_fire_at).limit(8)
    )).scalars().all()
    return [{"time": to_local(r.next_fire_at, tz).strftime("%H:%M"), "title": r.title, "kind": r.kind} for r in rows]


async def _goal_steps(s: AsyncSession, user: User) -> list[dict]:
    from .goals import day_text

    today = now_local(user.timezone).date()
    soon = (today + timedelta(days=3)).isoformat()
    rows = (await s.execute(
        select(GoalStep, Goal).join(Goal, Goal.id == GoalStep.goal_id)
        .where(GoalStep.user_id == user.id, GoalStep.done.is_(False), GoalStep.due.is_not(None), GoalStep.due <= soon,
               Goal.status == "active")
        .order_by(GoalStep.due).limit(4)
    )).all()
    out = []
    for st, g in rows:
        late = (today - datetime.fromisoformat(st.due).date()).days
        out.append({"goal_id": g.id, "goal": g.title, "step": st.title,
                    "due_text": f"已过 {late} 天" if late > 0 else ("今天" if late == 0 else day_text(st.due)),
                    "overdue": late > 0})
    return out


async def build(s: AsyncSession, user: User, *, refresh_topics: bool = True, check_mail: bool = False) -> Briefing:
    """生成（或重新生成）今天的早报。
    - refresh_topics=False：用户打开时当场生成，不去搜话题（要等太久），只用已有结果。
    - check_mail=True：早间定时打招呼时顺手检查邮箱，有重要新信直接汇入早报，不拆两条消息刷屏。
    """
    from ..agent import llm, maildigest
    from ..schemas import agent_name_of
    from . import ideas, money, people, usage

    tz = user.timezone
    local = now_local(tz)
    hour = local.hour
    hello_base = "早上好" if hour < 11 else ("中午好" if hour < 13 else ("下午好" if hour < 17 else "晚上好"))
    greet_push = f"{user.user_title}，{hello_base}" if user.user_title else hello_base
    weather = await _weather(user)
    from . import topics, werun

    steps_y = await werun.yesterday(s, user) if user.werun else None
    cover: dict = {
        "type": "cover",
        "hello": hello_base,  # 小程序封面 .bf-hello 为 96rpx 大字，保持 3 字避免折行溢出
        "user_title": user.user_title or "",
        "date_text": f"{local.month}月{local.day}日 周{WEEKDAY_CN[local.weekday()]}",
        "weather": weather,
        "steps_yesterday": steps_y,
    }
    slides: list[dict] = [cover]
    facts = []
    mail_actions: list[dict] = []
    if check_mail:
        try:
            mail_res = await maildigest.scan_new(s, user)
        except Exception as e:  # noqa: BLE001  邮箱出错不影响早报发送
            log.warning("用户 %s 早报顺手查邮箱失败：%s", user.id, e.__class__.__name__)
            await s.rollback()
            await s.refresh(user)
            mail_res = {"status": "error", "checked": False, "emails": [], "prop_items": [], "actions": []}
        if mail_res["status"] == "found":
            chosen = mail_res["emails"]
            cover["mail"] = [
                {"from": c["from"], "subject": c["subject"][:30], "why": c.get("why") or ""}
                for c in chosen[:5]
            ]
            if mail_res["prop_items"]:
                cover["mail_props"] = [it["label"] for it in mail_res["prop_items"]]
            mail_actions = mail_res["actions"]
            facts.append(
                "重要新邮件："
                + "；".join(f"{c['from']}「{c['subject'][:24]}」" + (f"（{c['why']}）" if c.get("why") else "") for c in chosen[:3])
            )
        elif mail_res.get("checked"):
            cover["mail_checked"] = True
            facts.append("顺手查过邮箱，昨晚到今早没有需要处理的要紧新邮件")
    if weather:
        facts.append(f"天气：{weather['city']} {weather['text']}，{weather['low']}–{weather['high']}°，降雨概率 {weather['rain_chance']}%")
    sched = await _schedule(s, user)
    if sched:
        slides.append({"type": "schedule", "title": "今天的安排", "items": sched})
        facts.append("今天的安排：" + "；".join(f"{x['time']} {x['title']}" for x in sched))
    dates = [{"person_id": p.id, "name": p.name, "label": o["label"], "days_left": o["days_left"],
              "next_text": o["next_text"], "lunar": o["lunar"]}
             for p, o in await people.upcoming(s, user, within_days=14, limit=3)]
    if dates:
        slides.append({"type": "dates", "title": "快到的日子", "items": dates})
        facts.append("快到的日子：" + "；".join(f"{d['name']}{d['label']}还有 {d['days_left']} 天" for d in dates))
    ov = await money.overview(s, user)
    bills_due = [b for b in ov["bills"] if b["days_left"] <= 3]
    total = next((b for b in ov["budgets"] if b["category"] == money.TOTAL), None)
    if bills_due or ov["total_spent"] or total:
        slides.append({"type": "money", "title": "钱", "month_total": ov["total_spent"],
                       "budget": total["amount"] if total else None, "bills_due": bills_due})
        if bills_due:
            facts.append("快到期的固定支出：" + "；".join(f"{b['name']} {b['amount']:g} 元 {b['next_due_text']}" for b in bills_due))
    from . import records

    todo = [g for g in await records.todo_day(s, user) if any(not i["done"] for i in g["items"])]
    stale: list[str] = []
    if todo:
        slides.append({"type": "todo", "title": "今天要做", "groups": todo})
        facts.append("今天要做（按用户的分组）：" + records.render_todo(todo).replace("\n", " "))
        stale = [f"{i['content']}（{i['due_text']}）" for g in todo for i in g["items"]
                 if not i["done"] and _late_days(i) >= STALE_DAYS]
        if stale:
            facts.append("拖了几天的：" + "；".join(stale[:3]))
    if stale:
        gap = _free_gap(sched, local)
        if gap:
            facts.append("空着的时间：" + gap)
    steps = await _goal_steps(s, user)
    if steps:
        slides.append({"type": "goals", "title": "今天推进一步", "items": steps})
        facts.append("目标该推进的步骤：" + "；".join(f"{x['goal']}：{x['step']}（{x['due_text']}）" for x in steps))
    try:
        fresh = await ideas.generate(s, user)
    except Exception as e:  # noqa: BLE001  模型出错不影响早报其余部分
        log.warning("用户 %s 想点子失败：%s", user.id, e.__class__.__name__)
        await s.rollback()
        await s.refresh(user)
        fresh = []
    await s.commit()  # 先把点子和用量落库，SQLite 不要在下一次模型调用期间一直占着写锁
    if fresh:
        slides.append({"type": "ideas", "title": "它想到的", "items": [ideas.idea_out(i, tz) for i in fresh[:3]]})
    # 关注的话题：今天还没查的先查一遍（最多花 40 秒），查到的放一页
    if refresh_topics:
        await topics.refresh_due(s, user, budget=20)  # 一般早就由 topic_refreshes 查好了，这里只补漏
    picked = await topics.today_items(s, user)
    if picked:
        slides.append({"type": "topics", "title": "你关注的", "items": picked})
        facts.append("关注的话题今天有：" + "；".join(f"{x['topic']}：{x['summary']}" for x in picked[:3]))
    if steps_y:
        facts.append(f"昨天走了 {steps_y} 步" + (f"（目标 {user.step_goal}）" if user.step_goal else ""))

    intro = ""
    if facts and not await usage.over_limit(s, user, 0.9):
        try:
            intro = (await llm.complete([{"role": "user", "content": INTRO_PROMPT.format(
                name=agent_name_of(user), hello=greet_push, facts="\n".join(f"- {f}" for f in facts))}],
                model=llm.cheap_model()) or "").strip()
            await usage.add(s, user, 1)
            await s.commit()  # 落库用量后再调安全审核，避免慢速审核期间占着写锁
        except Exception as e:  # noqa: BLE001
            log.warning("用户 %s 早报开场白没写成：%s", user.id, e.__class__.__name__)
            intro = ""
    if intro:
        from . import safety

        intro, _ = await safety.sanitize_ai_output(user, intro, fallback="今天的几件事都在下面，翻一翻。", scene=2)
    if not intro:
        intro = "今天没什么要赶的事，按自己的节奏来。" if not facts else "今天的几件事都在下面，翻一翻。"

    day = local.strftime("%Y-%m-%d")
    b = (await s.execute(select(Briefing).where(Briefing.user_id == user.id, Briefing.day == day))).scalar_one_or_none()
    if b is None:
        b = Briefing(user_id=user.id, day=day)
        s.add(b)
    b.intro, b.slides = intro[:300], slides
    b._mail_actions = mail_actions
    await s.flush()
    return b


STALE_DAYS = 2  # 「已过」几天以上算拖着
LIST_MAX = 5  # 推送里最多列几件


def _late_days(item: dict) -> int:
    t = item.get("due_text") or ""
    if t.startswith("已过"):
        try:
            return int(t.replace("已过", "").replace("天", "").strip())
        except ValueError:
            return 0
    return 0


def _free_gap(sched: list[dict], local: datetime) -> str:
    """今天接下来第一件定了时间的事之前，空着 2 小时以上就说出来（模型据此建议先做哪件）。"""
    now_hm = local.strftime("%H:%M")
    later = [x for x in sched if x["kind"] != "followup" and x["time"] > now_hm]
    if not later:
        return "今天接下来没有定了时间的事"
    hh, mm = (int(v) for v in later[0]["time"].split(":"))
    gap = (hh * 60 + mm) - (local.hour * 60 + local.minute)
    return f"现在到 {later[0]['time']}（{later[0]['title']}）之前" if gap >= 120 else ""


_GREET_WORDS = ("早上好", "上午好", "中午好", "下午好", "晚上好", "早安", "早")
_PUNCT_STRIP = " ，,。！!、:：；;\n\r\t"


def _strip_leading_greeting(intro: str, title: str, hello_base: str) -> str:
    """剥离模型开场白开头重复的称呼/问候语（如「老大，早上好。」），避免与前缀拼接成双份打招呼。"""
    s = (intro or "").strip()
    if not s:
        return ""
    tokens: list[str] = []
    if title:
        tokens.append(re.escape(title))
    if hello_base and hello_base not in _GREET_WORDS:
        tokens.append(re.escape(hello_base))
    tokens.extend(re.escape(w) for w in _GREET_WORDS)
    pat = re.compile(rf"^(?:{'|'.join(tokens)})(?=[{_PUNCT_STRIP}]|$)[{_PUNCT_STRIP}]*")
    while s:
        m = pat.match(s)
        if not m or m.end() == 0:
            break
        s = s[m.end():].lstrip(_PUNCT_STRIP)
    return s


def push_text(b: Briefing) -> str:
    """推到微信的早报正文：开场白 + 今天要做（⏰ 安排、⬜ 待办）+ 快到的日子和要付的钱。没有的不写。"""
    slides = {x.get("type"): x for x in (b.slides or [])}
    cover = slides.get("cover") or {}
    hello_base = cover.get("hello") or "早上好"
    title = (cover.get("user_title") or "").strip()
    hello = f"{title}，{hello_base}" if title and not hello_base.startswith(title) else hello_base
    intro = _strip_leading_greeting(b.intro or "", title, hello_base)
    lines = [f"{hello}。{intro}".strip() if intro else f"{hello}。"]
    sched = [x for x in (slides.get("schedule") or {}).get("items", []) if x.get("kind") != "followup"]
    items = [i for g in (slides.get("todo") or {}).get("groups", []) for i in g.get("items", [])]
    total = len(sched) + len(items)
    if total:
        done = sum(1 for i in items if i.get("done"))
        rows = [f"⏰ {x['time']} {x['title']}" for x in sched]
        rows += [f"⬜ {i['content']}" + (f"（{i['due_text']}）" if _late_days(i) else "") for i in items if not i.get("done")]
        lines += ["", f"今天要做：完成 {done}/{total}", *rows[:LIST_MAX]]
        if len(rows) > LIST_MAX:
            lines.append(f"……还有 {len(rows) - LIST_MAX} 件")
    extra = []
    for d in (slides.get("dates") or {}).get("items", []):
        if d.get("days_left", 99) <= 3:
            when = "就是今天" if d["days_left"] == 0 else ("就是明天" if d["days_left"] == 1 else f"还有 {d['days_left']} 天")
            extra.append(f"{d['name']}的{d['label']}{when}，{d['next_text']}" + ("（农历）" if d.get("lunar") else ""))
    for bill in (slides.get("money") or {}).get("bills_due", []):
        if bill.get("days_left", 99) <= 1:
            extra.append(f"{bill['name']} {bill['amount']:g} 元，{bill['next_due_text']}要付")
    if extra:
        lines += [""] + extra
    cover = slides.get("cover") or {}
    mail_items = cover.get("mail") or []
    if mail_items:
        lines += ["", f"📧 顺手看了眼邮箱（{len(mail_items)} 封要关注）："]
        for i, c in enumerate(mail_items[:5]):
            why = f"——{c['why']}" if c.get("why") else ""
            lines.append(f"{i + 1}. {c['from']}：{c['subject']}{why}")
        mail_props = cover.get("mail_props") or []
        if mail_props:
            lines += ["可顺手帮你记下：", *(f"- {lbl}" for lbl in mail_props), "回「好」我直接办好，也可以在小程序里勾选。"]
    elif cover.get("mail_checked"):
        lines += ["", "📧 顺手看过了邮箱，暂无要紧新信。"]
    return "\n".join(lines)


def _mail_fallback_text(b: Briefing, user: User) -> str:
    cover = next((x for x in (b.slides or []) if x.get("type") == "cover"), None) or {}
    mail_items = cover.get("mail") or []
    if not mail_items:
        return ""
    prefix = f"{user.user_title}，" if user.user_title else ""
    lines = [f"{prefix}今天早报顺手查到 {len(mail_items)} 封要关注的邮件："]
    for i, c in enumerate(mail_items[:5]):
        why = f"——{c['why']}" if c.get("why") else ""
        lines.append(f"{i + 1}. {c['from']}：{c['subject']}{why}")
    mail_props = cover.get("mail_props") or []
    if mail_props:
        lines += ["", "可顺手帮你记下：", *(f"- {lbl}" for lbl in mail_props), "回「好」我直接办好，也可以在小程序里勾选。"]
    return "\n".join(lines)


def briefing_out(b: Briefing, tz: str) -> dict:
    return {"day": b.day, "intro": b.intro, "slides": b.slides or [], "read": b.read_at is not None,
            "created_at": iso_local(b.created_at, tz)}


async def today(s: AsyncSession, user: User) -> Briefing | None:
    return (await s.execute(
        select(Briefing).where(Briefing.user_id == user.id, Briefing.day == today_str(user))
    )).scalar_one_or_none()


async def push(s: AsyncSession, user: User, b: Briefing) -> bool:
    """推一条「今天的早报」：只在服务号窗口里还剩 2 条以上时发，不用小程序订阅额度（那是留给提醒的）。
    发不了时如果查到了重要新邮件，仍写入聊天记录与「你不在时」，不漏邮件。返回是否实际推送到微信。"""
    from ..models import Message
    from ..reminders import delivery
    from . import inbox

    mail_actions = getattr(b, "_mail_actions", None) or None
    sent = False
    if b.read_at is None and await delivery.oa_allowed(s, user, "digest"):
        text = push_text(b)
        link = delivery.mp_link("翻翻今天的早报", "pages/briefing/index")
        body = delivery.fit_oa(text, "", suffix="\n" + link)
        if await delivery.send_oa(s, user, delivery.keep_alive_note(user, body)):
            s.add(Message(user_id=user.id, role="assistant", text=text, channel="push", actions=mail_actions))
            user.last_proactive_at = utcnow()  # 刚打完早间招呼，不让 proactive 紧跟着再发一条
            sent = True
    if not sent:
        fb = _mail_fallback_text(b, user)
        if fb:
            s.add(Message(user_id=user.id, role="assistant", text=fb, channel="push", actions=mail_actions))
            await inbox.put(s, user, fb)
    b.pushed = True
    await s.flush()
    return sent


def mark_read(b: Briefing) -> None:
    if b.read_at is None:
        b.read_at = utcnow()
