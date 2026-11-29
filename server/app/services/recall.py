"""统一回想：一句话同时翻记忆、聊天记录、收藏、文档、日记、身边的人、发来过的图片和文件（抄出的文字），
连了邮箱再翻邮件。结果合在一起按相关度排，每条写明来自哪里、什么时候——
「我上次说的那家店叫什么」「妈妈的体检报告放哪了」不用模型挨个工具去试。

各来源的分数不完全可比：都用「字的二元组」重合度打底（记忆另有向量分），再按来源乘一个小权重。
"""

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Attachment, Document, JournalEntry, Person, User
from ..timeutil import human_time, utcnow
from . import memory

log = logging.getLogger(__name__)

SOURCES = ("memory", "chat", "saved", "docs", "journal", "people", "files", "email")
LABELS = {"memory": "记忆", "chat": "聊天", "saved": "收藏", "docs": "文档", "journal": "日记", "people": "身边的人",
          "files": "发来的图片和文件", "email": "邮件"}
WEIGHT = {"memory": 1.15, "people": 1.1, "chat": 1.0, "saved": 1.0, "docs": 1.0, "journal": 0.95, "files": 0.95, "email": 0.9}


def _probes(query: str) -> list[str]:
    g = memory._grams(query)
    return sorted(g, key=len, reverse=True)[:8]


async def recall(s: AsyncSession, user: User, query: str, sources: list[str] | None = None, k: int = 8) -> list[dict]:
    query = (query or "").strip()
    if not query:
        return []
    want = [x for x in (sources or SOURCES) if x in SOURCES]
    qg = memory._grams(query)
    probes = _probes(query)
    tz = user.timezone
    out: list[dict] = []

    def add(src: str, score: float, title: str, snippet: str, when, ref: dict) -> None:
        if score > 0:
            out.append({"source": src, "source_label": LABELS[src], "score": round(score * WEIGHT[src], 3),
                        "title": (title or "")[:60], "snippet": (snippet or "")[:240],
                        "when": when if isinstance(when, str) else (human_time(when, tz) if when else ""), "ref": ref})

    if "memory" in want:
        for m, sc in await memory.search(s, user, query, k=6):
            add("memory", sc, m.content[:40], m.content, m.created_at, {"memory_id": m.id})
    if "chat" in want:
        now_id = (memory.current_source.get() or {}).get("msg_id")  # 用户刚问的这句话本身不算
        for m in await memory.search_messages(s, user, query, k=7):
            if now_id and m["id"] >= now_id:
                continue
            add("chat", memory.keyword_score(qg, m["text"]), f"{m['who']}说", m["text"], m["when"], {"message_id": m["id"]})
    if "saved" in want:
        from . import saved

        for it, sc in await saved.search(s, user, query, k=4):
            add("saved", sc, it.title, (it.summary or it.note or "")[:240], it.created_at, {"item_id": it.id})
    if "docs" in want and probes:
        rows = (await s.execute(select(Document).where(
            Document.user_id == user.id, or_(*[Document.title.contains(p) for p in probes],
                                             *[Document.content.contains(p) for p in probes])).limit(60))).scalars().all()
        for d in rows:
            sc = memory.keyword_score(qg, f"{d.title} {d.title} {(d.content or '')[:2000]}")
            add("docs", sc, d.title, (d.content or "")[:240], d.updated_at, {"doc_id": d.id})
    if "journal" in want and probes:
        rows = (await s.execute(select(JournalEntry).where(
            JournalEntry.user_id == user.id, or_(*[JournalEntry.text.contains(p) for p in probes])).limit(60))).scalars().all()
        for e in rows:
            add("journal", memory.keyword_score(qg, e.text or ""), f"{e.day} 的日记", e.text or "", e.updated_at,
                {"day": e.day})
    if "people" in want:
        rows = (await s.execute(select(Person).where(Person.user_id == user.id).limit(300))).scalars().all()
        for p in rows:
            hay = f"{p.name} {' '.join(p.aliases or [])} {p.relation or ''} {p.notes or ''} {p.address or ''}"
            sc = memory.keyword_score(qg, hay)
            if p.name and p.name in query:
                sc = max(sc, 0.6)
            add("people", sc, p.name, (p.notes or "").replace("\n", "；")[:240], p.updated_at, {"person_id": p.id})
    if "files" in want and probes:
        rows = (await s.execute(select(Attachment).where(
            Attachment.user_id == user.id, Attachment.created_at >= utcnow() - timedelta(days=365),
            or_(*[Attachment.text.contains(p) for p in probes])).order_by(Attachment.id.desc()).limit(80))).scalars().all()
        for a in rows:
            add("files", memory.keyword_score(qg, f"{a.name} {(a.text or '')[:2000]}"), a.name,
                (a.text or "")[:240], a.created_at, {"attachment_id": a.id})
    if "email" in want:
        out += await _email(s, user, query, tz)
    out.sort(key=lambda x: -x["score"])
    return out[:k]


async def _email(s: AsyncSession, user: User, query: str, tz: str) -> list[dict]:
    from . import mail

    try:
        if await mail.get_account(s, user) is None:
            return []
        words = [w for w in query.split() if w][:3] or [query[:8]]
        found = await asyncio.wait_for(mail.search(s, user, " ".join(words), days=90, limit=4), 12)
    except Exception as e:  # noqa: BLE001  邮箱慢或连不上：别的来源照样返回
        log.info("回想时没翻成邮件：%s", e.__class__.__name__)
        return []
    qg = memory._grams(query)
    return [{"source": "email", "source_label": LABELS["email"],
             "score": round(memory.keyword_score(qg, f"{m['subject']} {m['from']} {m.get('snippet', '')}") * WEIGHT["email"], 3),
             "title": m["subject"][:60], "snippet": f"{m['from']}：{m.get('snippet', '')}"[:240], "when": "",
             "ref": {"email_uid": m["uid"]}} for m in found]
