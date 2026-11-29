"""收藏：转发的文章、链接、图片、文件、随手记。

存的时候读全文、用便宜模型写 2-4 条要点和标签、算向量；找的时候和记忆一样，向量 0.7 + 关键词 0.3。
"""

import json
import logging
import re

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Attachment, SavedItem, User
from ..timeutil import iso_local
from .memory import _grams

log = logging.getLogger(__name__)

KINDS = {"link": "文章", "image": "图片", "file": "文件", "note": "随手记"}
MAX_CONTENT = 50000
MAX_ITEMS = 2000

SUMMARY_PROMPT = """给下面这份用户收藏的内容写要点。只输出一个 JSON 对象，不要别的文字：
{{"title": "标题（原标题能用就用原标题，没有就起一个，20 字以内）", "summary": "- 要点一\\n- 要点二", "tags": ["标签"]}}

要求：summary 2-4 行，每行以「- 」开头、30 字以内，写具体结论和数字，不写「本文介绍了」；tags 1-3 个，2-4 个字的主题词。

原标题：{title}
内容：
{content}
"""


def item_out(it: SavedItem, tz: str, att: Attachment | None = None, *, with_content: bool = False) -> dict:
    from ..media import signed_url

    out = {
        "id": it.id, "kind": it.kind, "kind_text": KINDS.get(it.kind, "收藏"), "title": it.title or "（无标题）",
        "url": it.url, "source": it.source or "", "summary": it.summary or "", "tags": it.tags or [],
        "image_url": signed_url(att) if (att is not None and it.kind == "image") else None,
        "cover": it.cover or None,
        "note": it.note or "", "created_at": iso_local(it.created_at, tz),
    }
    if with_content:
        out["content"] = it.content or ""
    return out


async def out_many(s: AsyncSession, user: User, items: list[SavedItem], *, with_content: bool = False) -> list[dict]:
    ids = {it.attachment_id for it in items if it.attachment_id}
    atts = {}
    if ids:
        atts = {a.id: a for a in (await s.execute(select(Attachment).where(Attachment.id.in_(ids)))).scalars()}
    return [item_out(it, user.timezone, atts.get(it.attachment_id), with_content=with_content) for it in items]


async def get_own(s: AsyncSession, user: User, item_id) -> SavedItem:
    try:
        it = await s.get(SavedItem, int(str(item_id).lstrip("vV")))
    except (TypeError, ValueError):
        it = None
    if it is None or it.user_id != user.id:
        raise LookupError("找不到这条收藏")
    return it


async def _summarize(s: AsyncSession, user: User, title: str, content: str) -> dict:
    from ..agent import llm
    from . import usage

    if len(content.strip()) < 40:
        return {"title": title or content.strip()[:20], "summary": "", "tags": []}
    raw = await llm.complete(
        [{"role": "user", "content": SUMMARY_PROMPT.format(title=title or "（无）", content=content[:6000])}],
        model=llm.cheap_model(),
    )
    await usage.add(s, user, 1)
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    tags = [str(t).strip()[:8] for t in (data.get("tags") or []) if str(t).strip()][:3]
    lines = [ln.strip() for ln in str(data.get("summary") or "").splitlines() if ln.strip()]
    summary = "\n".join(ln if ln.startswith("- ") else "- " + ln.lstrip("-•· ") for ln in lines[:4])
    return {"title": (title or str(data.get("title") or "")).strip()[:200], "summary": summary, "tags": tags}


async def _finish(s: AsyncSession, user: User, it: SavedItem) -> SavedItem:
    from ..agent import embed

    meta = await _summarize(s, user, it.title, it.content)
    it.title = it.title or meta["title"] or it.content.strip()[:20]
    it.summary, it.tags = meta["summary"], meta["tags"]
    vec = await embed.embed([f"{it.title}\n{it.summary}\n{it.note}"])
    it.embedding = vec[0] if vec else None
    s.add(it)
    await s.flush()
    from . import automations

    await automations.emit_safe(s, user, "saved", {"title": it.title, "source": it.source or "", "url": it.url or "",
                                                    "tags": list(it.tags or []), "summary": (it.summary or "")[:300],
                                                    "item_id": it.id},
                                f"收藏了：《{it.title[:40]}》", dedupe=f"s{it.id}")
    return it


async def _check_room(s: AsyncSession, user: User) -> None:
    from sqlalchemy import func

    n = (await s.execute(select(func.count()).select_from(SavedItem).where(SavedItem.user_id == user.id))).scalar_one()
    if n >= MAX_ITEMS:
        raise ValueError(f"收藏满 {MAX_ITEMS} 条了，先删掉一些旧的")


async def save_link(s: AsyncSession, user: User, url: str, note: str = "") -> tuple[SavedItem, bool]:
    """返回 (收藏, 是否新建)。同一个链接存过就只更新备注。"""
    from ..agent import info

    url = (url or "").strip()
    if not re.match(r"^https?://", url):
        raise ValueError("要一个 http 或 https 开头的链接")
    old = (
        await s.execute(select(SavedItem).where(SavedItem.user_id == user.id, SavedItem.url == url[:1000]))
    ).scalars().first()
    if old is not None:
        if note:
            old.note = note[:500]
        return old, False
    await _check_room(s, user)
    page = await info.read_webpage(url, limit=MAX_CONTENT)
    it = SavedItem(user_id=user.id, kind="link", url=url[:1000], note=(note or "")[:500])
    if page.get("ok"):
        it.title, it.content, it.source = page.get("title") or "", page.get("text") or "", page.get("site") or ""
        it.cover = page.get("image") or None
    else:
        it.title, it.content = "", ""
        it.source = re.sub(r"^https?://(www\.)?([^/]+).*$", r"\2", url)[:100]
    return await _finish(s, user, it), True


async def save_attachment(s: AsyncSession, user: User, att: Attachment, note: str = "", title: str = "") -> SavedItem:
    await _check_room(s, user)
    it = SavedItem(user_id=user.id, kind="image" if att.kind == "image" else "file", attachment_id=att.id,
                   title=(title or (att.name if att.kind != "image" else "")).strip()[:200],
                   content=(att.text or "")[:MAX_CONTENT], note=(note or "")[:500])
    return await _finish(s, user, it)


async def save_note(s: AsyncSession, user: User, text: str, title: str = "") -> SavedItem:
    text = (text or "").strip()
    if not text:
        raise ValueError("没有要存的内容")
    await _check_room(s, user)
    it = SavedItem(user_id=user.id, kind="note", title=(title or "").strip()[:200], content=text[:MAX_CONTENT])
    return await _finish(s, user, it)


async def search(s: AsyncSession, user: User, query: str, k: int = 5, *, use_vector: bool = True,
                 min_score: float = 0.12) -> list[tuple[SavedItem, float]]:
    """只取打分要用的几列（不读全文），算完分再把前 k 条整行取出来。
    关键词分用「这句话的两字片段有多少出现在标题、要点、标签、备注、来源里」，长文章不会因为正文长被压分。"""
    from ..agent import embed

    query = (query or "").strip()
    if not query:
        return []
    cols = [SavedItem.id, SavedItem.title, SavedItem.summary, SavedItem.tags, SavedItem.note, SavedItem.source]
    if use_vector:
        cols.append(SavedItem.embedding)
    rows = (
        await s.execute(select(*cols).where(SavedItem.user_id == user.id).order_by(SavedItem.id.desc()).limit(MAX_ITEMS))
    ).all()
    if not rows:
        return []
    qg = _grams(query)
    qv = (await embed.embed([query]) or [None])[0] if use_vector else None
    scored = []
    for r in rows:
        dg = _grams(f"{r.title}\n{r.summary}\n{' '.join(r.tags or [])}\n{r.note}\n{r.source}")
        kw = len(qg & dg) / len(qg) if qg else 0.0
        emb = getattr(r, "embedding", None)
        score = 0.7 * embed.cosine(qv, emb) + 0.3 * kw if (qv and emb) else kw
        if score >= min_score:
            scored.append((r.id, score))
    scored.sort(key=lambda x: -x[1])
    top = scored[:k]
    if not top:
        return []
    found = {it.id: it for it in (await s.execute(select(SavedItem).where(SavedItem.id.in_([i for i, _ in top])))).scalars()}
    return [(found[i], sc) for i, sc in top if i in found]


# 这句话像是在问收藏里的东西，才在系统提示里带上收藏检索结果
CUE = re.compile(r"存过|收藏|那篇|文章|之前看|上次看|看过的|链接|公众号")


async def list_items(s: AsyncSession, user: User, q: str = "", kind: str = "", limit: int = 100) -> list[SavedItem]:
    stmt = select(SavedItem).where(SavedItem.user_id == user.id)
    if kind in KINDS:
        stmt = stmt.where(SavedItem.kind == kind)
    q = (q or "").strip()
    if q:
        like = f"%{q[:50]}%"
        stmt = stmt.where(or_(SavedItem.title.like(like), SavedItem.summary.like(like), SavedItem.content.like(like),
                              SavedItem.note.like(like), SavedItem.source.like(like)))
    return list((await s.execute(stmt.order_by(SavedItem.id.desc()).limit(limit))).scalars().all())


def render_hits(hits: list[tuple[SavedItem, float]]) -> str:
    return "\n".join(
        f"- [v{it.id}] {KINDS.get(it.kind, '收藏')}《{it.title}》{('（' + it.source + '）') if it.source else ''}："
        + (it.summary or "").replace("\n", " ")[:160]
        for it, _ in hits
    )
