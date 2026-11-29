"""它想到的（参考 Muse 的 Ideas）：根据记着的事，主动提出两三件可以替用户办的事，用户点「好」就开始办。

每天和早报一起想一批；3 天没处理的过期；用户手动「换一批」6 小时内最多一次。
"""

import json
import logging
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Goal, Idea, Message, SavedItem, Space, User
from ..timeutil import iso_local, utcnow

log = logging.getLogger(__name__)
FEATURES = {"people", "goals", "money", "saved", "docs", "remind", "family", "lists", "habits", "spaces"}
REFRESH_GAP = timedelta(hours=6)

PROMPT = """你是用户的私人助理。根据下面你知道的情况，想出最多 3 件你现在就能主动替用户办、而且他大概率会想要的事。

要求：
- 每件都要基于下面列出的具体事实（人名、日期、目标、账单、收藏、最近聊的事），在 why 里点明依据；不要泛泛的「多喝水」「早点睡」。
- 是你能做的事：查资料比价、做计划、写东西（祝福、请假条、邮件草稿）、设提醒、整理清单、搭专属页面、复盘。不能是需要用户自己去做的事。
- 和「最近已经提过的点子」不重复。想不出好的就少给，宁缺毋滥，可以输出 []。
- kind：需要多步查资料、比较、整理的用 task（放到后台办）；写东西、设提醒、搭页面这类聊两句就能办的用 chat。
- prompt 写成用户会对你说的一句话（第一人称、具体，带上关键信息），用户点「好」时就当他说了这句。

只输出 JSON 数组，每项：{{"title": "20 字以内、动词开头", "why": "40 字以内", "prompt": "…", "feature": "people|goals|money|saved|docs|remind|family|lists|habits|spaces", "kind": "task|chat"}}

{context}

最近已经提过的点子：
{recent}
"""


def idea_out(i: Idea, tz: str) -> dict:
    return {"id": i.id, "title": i.title, "why": i.why, "feature": i.feature, "kind": i.kind,
            "created_at": iso_local(i.created_at, tz)}


async def pending(s: AsyncSession, user: User, limit: int = 5) -> list[Idea]:
    await expire(s, user)
    return list((await s.execute(
        select(Idea).where(Idea.user_id == user.id, Idea.status == "new").order_by(Idea.id.desc()).limit(limit)
    )).scalars().all())


async def expire(s: AsyncSession, user: User) -> None:
    await s.execute(update(Idea).where(Idea.user_id == user.id, Idea.status == "new",
                                       Idea.created_at < utcnow() - timedelta(days=3)).values(status="expired"))


async def _context(s: AsyncSession, user: User) -> str:
    from . import memory, money, people

    tz = user.timezone
    parts = []
    profile = await memory.get_profile(s, user)
    parts.append("## 关于用户\n" + memory.render_profile(profile)[:1500])
    soon = await people.upcoming(s, user, within_days=21, limit=5)
    if soon:
        parts.append("## 快到的日子\n" + "\n".join(
            f"- {p.name}的{o['label']}：{o['next_text']}，还有 {o['days_left']} 天；关于 TA：{'；'.join(people.person_out(p, tz)['notes'][:4]) or '（没记什么）'}"
            for p, o in soon))
    goals = (await s.execute(select(Goal).where(Goal.user_id == user.id, Goal.status == "active").limit(5))).scalars().all()
    if goals:
        from . import goals as goals_svc

        lines = []
        for g in goals:
            o = await goals_svc.goal_out(s, user, g, with_steps=False)
            nxt = o["next_step"]
            lines.append(f"- {g.title}（{o['done']}/{o['total']} 步）" + (f"，下一步：{nxt['title']} {nxt['due_text']}" if nxt else ""))
        parts.append("## 目标\n" + "\n".join(lines))
    bills = [money.bill_out(b, user) for b in await money.bills(s, user)]
    if bills:
        parts.append("## 固定支出\n" + "\n".join(
            f"- {b['name']} {b['amount']:g} 元，{b['cycle_text']}，下次 {b['next_due_text']}" + ("（自动续费）" if b["auto_renew"] else "")
            for b in bills[:8]))
    saved = (await s.execute(select(SavedItem).where(SavedItem.user_id == user.id).order_by(SavedItem.id.desc()).limit(5))).scalars().all()
    if saved:
        parts.append("## 最近收藏\n" + "\n".join(f"- 《{x.title}》{'、'.join(x.tags or [])}" for x in saved))
    spaces = (await s.execute(select(Space).where(Space.user_id == user.id).limit(5))).scalars().all()
    if spaces:
        parts.append("## 专属页面\n" + "\n".join(f"- {x.title}：{x.description}" for x in spaces))
    msgs = (await s.execute(
        select(Message).where(Message.user_id == user.id, Message.role == "user",
                              Message.created_at >= utcnow() - timedelta(days=3))
        .order_by(Message.id.desc()).limit(12)
    )).scalars().all()
    if msgs:
        parts.append("## 最近三天用户说过的话\n" + "\n".join(f"- {m.text[:80]}" for m in reversed(msgs)))
    return "\n\n".join(parts)


async def generate(s: AsyncSession, user: User, *, force: bool = False) -> list[Idea]:
    """想一批新点子（最多 3 个）。force=False 时如果最近 6 小时已经想过就不再想。"""
    from ..agent import llm
    from . import usage

    last = max(filter(None, [
        _last_try.get(user.id),
        (await s.execute(select(Idea.created_at).where(Idea.user_id == user.id).order_by(Idea.id.desc()).limit(1))).scalar(),
    ]), default=None)
    if last and utcnow() - last < REFRESH_GAP and not force:
        return await pending(s, user)
    _last_try[user.id] = utcnow()  # 没想出新点子也算试过，免得每点一次「换一批」就调一次模型
    if await usage.over_limit(s, user, 0.8):
        return await pending(s, user)
    context = await _context(s, user)
    if len(context) < 80:
        return []  # 还不了解用户，想不出靠谱的
    recent = (await s.execute(select(Idea.title).where(Idea.user_id == user.id,
                                                       Idea.created_at >= utcnow() - timedelta(days=14)))).scalars().all()
    raw = await llm.complete([{"role": "user", "content": PROMPT.format(context=context,
                                                                         recent="\n".join(f"- {t}" for t in recent) or "（无）")}],
                             model=llm.cheap_model())
    await usage.add(s, user, 1)
    items = _parse_list(raw)
    out = []
    for it in items[:3]:
        if not isinstance(it, dict) or not it.get("title") or not it.get("prompt"):
            continue
        feat = it.get("feature")
        out.append(Idea(user_id=user.id, title=str(it["title"]).strip()[:40], why=str(it.get("why") or "").strip()[:120],
                        prompt=str(it["prompt"]).strip()[:500],
                        feature=feat if isinstance(feat, str) and feat in FEATURES else "remind",
                        kind="task" if it.get("kind") == "task" else "chat"))
    if not out:
        return await pending(s, user)  # 没想出新的：旧的照留
    # 新的一批出来，旧的没处理的作废
    await s.execute(update(Idea).where(Idea.user_id == user.id, Idea.status == "new").values(status="expired"))
    for idea in out:
        s.add(idea)
    await s.flush()
    return out


_last_try: dict[int, object] = {}


def _parse_list(raw: str) -> list:
    """从模型输出里取第一个 JSON 数组（后面再有方括号也不影响）。"""
    text = raw or ""
    i = text.find("[")
    if i < 0:
        return []
    try:
        val, _ = json.JSONDecoder().raw_decode(text[i:])
    except ValueError:
        return []
    return val if isinstance(val, list) else []


async def get_own(s: AsyncSession, user: User, idea_id: int) -> Idea:
    i = await s.get(Idea, idea_id)
    if i is None or i.user_id != user.id:
        raise LookupError("找不到这个点子")
    return i
