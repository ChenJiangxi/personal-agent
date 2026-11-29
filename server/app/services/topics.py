"""关注的话题：用户说「每天告诉我 AI 圈的新闻」「帮我留意东京机票」，就记一个话题。
每天做早报前搜一次（只要最近几天的），去掉给过的链接，便宜模型挑最多 3 条、各写一句要点，进早报「你关注的」那页。
每人最多 5 个；手动「现在查一次」每个话题 1 小时一次。只需要盯一个条件、满足了再通知的，用 create_watch。
"""

import asyncio
import logging
import time
from datetime import timedelta
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Topic, User
from ..timeutil import human_time, iso_local, now_local, to_local, utcnow

log = logging.getLogger(__name__)

MAX_TOPICS = 5
MANUAL_GAP = timedelta(hours=1)
EXAMPLES = [
    {"title": "AI 圈新闻", "query": "人工智能 大模型 最新进展"},
    {"title": "新能源车降价", "query": "新能源汽车 降价 优惠 最新"},
    {"title": "考研动态", "query": "考研 政策 时间 最新消息"},
    {"title": "上海周末活动", "query": "上海 本周末 展览 演出 活动"},
]

PICK_PROMPT = """用户关注「{title}」。下面是今天搜到的结果。挑出和这个话题最相关、最新、有实际信息量的最多 3 条，
每条写一句 40 字以内的要点（说清发生了什么，带关键数字或名字），不要标题党、不要重复同一件事。没有值得说的就输出 []。

只输出 JSON 数组：[{{"i": 结果编号, "summary": "…"}}]

{results}"""


def topic_out(t: Topic, tz: str) -> dict:
    latest = None
    if t.latest:
        at = t.latest.get("at")
        from datetime import datetime

        when = datetime.fromisoformat(at) if at else None
        latest = {"day_text": human_time(when, tz) if when else "", "items": t.latest.get("items") or []}
    return {"id": t.id, "title": t.title, "query": t.query, "enabled": t.enabled, "latest": latest,
            "created_at": iso_local(t.created_at, tz)}


async def list_for(s: AsyncSession, user: User) -> list[Topic]:
    return list((await s.execute(select(Topic).where(Topic.user_id == user.id).order_by(Topic.id))).scalars().all())


async def get_own(s: AsyncSession, user: User, tid) -> Topic:
    try:
        t = await s.get(Topic, int(tid))
    except (TypeError, ValueError):
        t = None
    if t is None or t.user_id != user.id:
        raise LookupError("找不到这个话题")
    return t


async def create(s: AsyncSession, user: User, title: str, query: str = "") -> Topic:
    title = (title or "").strip()[:40]
    if len(title) < 2:
        raise ValueError("关注什么？说具体一点")
    n = (await s.execute(select(func.count()).select_from(Topic).where(Topic.user_id == user.id))).scalar_one()
    if n >= MAX_TOPICS:
        raise ValueError(f"最多关注 {MAX_TOPICS} 个话题，先取消一个")
    t = Topic(user_id=user.id, title=title, query=((query or "").strip() or title)[:200], enabled=True)
    s.add(t)
    await s.flush()
    return t


def _site(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")[:60]


async def refresh(s: AsyncSession, user: User, t: Topic) -> Topic:
    """搜一次、挑几条。搜索没配或出错时抛 ValueError（文字给用户看），不改原来的结果。"""
    from ..agent import info, llm
    from . import ideas, usage

    res = await info.web_search(t.query, count=8, recent=True)
    if not res.get("ok"):
        raise ValueError(res.get("error") or "搜索服务暂时不可用")
    seen = set(t.seen_urls or [])
    fresh = [r for r in res.get("results") or [] if r.get("url") and r["url"] not in seen][:8]
    t.last_run_at = utcnow()
    items: list[dict] = []
    if fresh:
        listing = "\n".join(f"[{i}] {r.get('title', '')}（{_site(r['url'])} {r.get('date', '')[:10]}）：{(r.get('snippet') or '')[:300]}"
                            for i, r in enumerate(fresh))
        raw = await llm.complete([{"role": "user", "content": PICK_PROMPT.format(title=t.title, results=listing)}],
                                 model=llm.cheap_model())
        await usage.add(s, user, 1)
        for it in ideas._parse_list(raw)[:3]:
            try:
                r = fresh[int(it.get("i"))]
            except (TypeError, ValueError, IndexError, AttributeError):
                continue
            items.append({"title": (r.get("title") or "")[:80], "summary": str(it.get("summary") or "")[:80],
                          "url": r["url"][:500], "site": _site(r["url"])})
    t.latest = {"at": utcnow().isoformat(), "items": items}
    t.seen_urls = ([*(t.seen_urls or []), *[x["url"] for x in items]])[-60:]
    await s.flush()
    return t


async def refresh_manual(s: AsyncSession, user: User, t: Topic) -> Topic:
    if t.last_run_at and utcnow() - t.last_run_at < MANUAL_GAP:
        mins = int((MANUAL_GAP - (utcnow() - t.last_run_at)).total_seconds() // 60) + 1
        raise ValueError(f"刚查过，{mins} 分钟后再试")
    t.last_run_at = utcnow()  # 先记下：查失败也算一次，免得连点每次都花钱
    await s.commit()
    return await refresh(s, user, t)


async def refresh_due(s: AsyncSession, user: User, budget: float = 40) -> None:
    """做早报前（后台作业里）：今天还没查过的话题各查一次。总共最多花 budget 秒，到点就停，剩下的明天再说。
    每个话题先记下「今天查过」再查：出错也不会在今天反复重试（每次都要搜索、调模型）。出错就停，不连累早报。"""
    today = now_local(user.timezone).date()
    ids = [t.id for t in await list_for(s, user)
           if t.enabled and not (t.last_run_at and to_local(t.last_run_at, user.timezone).date() == today)]
    t0 = time.monotonic()
    for tid in ids:
        left = budget - (time.monotonic() - t0)
        if left < 5:
            break
        t = await s.get(Topic, tid)
        if t is None:
            continue
        t.last_run_at = utcnow()
        await s.commit()
        try:
            await asyncio.wait_for(refresh(s, user, t), left)
            await s.commit()
        except ValueError as e:
            log.info("用户 %s 话题「%s」没查成：%s", user.id, t.title, e)
            await s.rollback()
            await s.refresh(user)
            return  # 搜索没配或挂了：别的话题也一样，不再试
        except Exception as e:  # noqa: BLE001  超时、模型出错
            log.warning("用户 %s 话题「%s」出错：%s", user.id, t.title, e.__class__.__name__)
            await s.rollback()
            await s.refresh(user)
            return


async def today_items(s: AsyncSession, user: User, limit: int = 4) -> list[dict]:
    """早报「你关注的」：今天查到的，每个话题最多 2 条，一共最多 limit 条。"""
    today = now_local(user.timezone).date()
    out = []
    for t in await list_for(s, user):
        if not t.enabled or not t.latest or not t.last_run_at or to_local(t.last_run_at, user.timezone).date() != today:
            continue
        for it in (t.latest.get("items") or [])[:2]:
            out.append({"topic": t.title, **it})
    return out[:limit]
