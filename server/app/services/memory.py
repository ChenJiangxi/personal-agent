"""记忆：画像（常驻提示、有上限）+ 记忆条目（按相关度检索）+ 聊天记录检索。

检索打分 = 0.7 × 向量相似度 + 0.3 × 关键词重合，再乘时间衰减（event 半衰期 30 天）。
中文没有分词，关键词用「字的二元组」重合度；没配向量模型时只用关键词。
"""

import math
import re
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..agent import embed
from ..models import Memory, Message, ProfileVersion, User, UserProfile
from ..timeutil import human_time, utcnow

CAPS = {"directives": 1500, "core": 2000}
KINDS = {"fact": "事实", "preference": "偏好", "event": "事件", "plan": "计划"}
EVENT_HALF_LIFE_DAYS = 30


class CapExceeded(Exception):
    def __init__(self, section: str, current: str, would_be: int):
        super().__init__(f"{section} 会变成 {would_be} 字，超过上限 {CAPS[section]}")
        self.section, self.current, self.would_be = section, current, would_be


# ---------- 画像 ----------

async def get_profile(s: AsyncSession, user: User) -> UserProfile:
    p = await s.get(UserProfile, user.id)
    if p is None:
        p = UserProfile(user_id=user.id, directives="", core="", version=0)
        s.add(p)
        await s.flush()
    return p


def render_profile(p: UserProfile) -> str:
    parts = []
    for section, title in (("directives", "用户希望你怎么做事"), ("core", "关于用户")):
        text = (getattr(p, section) or "").strip()
        n = len(text)
        pct = round(n * 100 / CAPS[section])
        parts.append(f"### {title} [{pct}% {n}/{CAPS[section]}]\n\n{text or '（还没有）'}")
    return "\n\n".join(parts)


async def snapshot(s: AsyncSession, user: User, p: UserProfile, reason: str) -> None:
    s.add(ProfileVersion(user_id=user.id, version=p.version, directives=p.directives, core=p.core, reason=reason))
    await s.flush()


def _lines(text: str) -> list[str]:
    return [ln for ln in (text or "").splitlines() if ln.strip()]


def apply_ops(text: str, operations: list[dict]) -> str:
    """operations: [{op: add, text}, {op: replace, old, text}, {op: remove, old}]，按行操作。"""
    lines = _lines(text)
    for op in operations:
        kind = op.get("op")
        new = (op.get("text") or "").strip()
        old = (op.get("old") or "").strip()
        if kind == "add" and new:
            if new not in lines:
                lines.append(new if new.startswith("- ") else f"- {new}")
        elif kind in ("replace", "remove"):
            idx = next((i for i, ln in enumerate(lines) if old and old in ln), None)
            if idx is None:
                raise ValueError(f"没找到要{'替换' if kind == 'replace' else '删除'}的那一行：{old}")
            if kind == "remove":
                lines.pop(idx)
            elif new:
                lines[idx] = new if new.startswith("- ") else f"- {new}"
        else:
            raise ValueError(f"不认识的操作：{kind}")
    return "\n".join(lines)


async def update_profile(s: AsyncSession, user: User, section: str, operations: list[dict] | None = None,
                         full_text: str | None = None, reason: str = "chat") -> UserProfile:
    if section not in CAPS:
        raise ValueError("section 只能是 directives 或 core")
    p = await get_profile(s, user)
    current = getattr(p, section) or ""
    new = full_text.strip() if full_text is not None else apply_ops(current, operations or [])
    if len(new) > CAPS[section]:
        raise CapExceeded(section, current, len(new))
    if new != current:
        await snapshot(s, user, p, reason)
        setattr(p, section, new)
        p.version += 1
        p.updated_at = utcnow()
        await s.flush()
    return p


# ---------- 记忆条目 ----------

def memory_out(m: Memory, tz: str) -> dict:
    from ..timeutil import iso_local

    return {
        "id": m.id, "kind": m.kind, "content": m.content, "importance": m.importance,
        "created_at": iso_local(m.created_at, tz), "valid_until": iso_local(m.valid_until, tz),
    }


async def add(s: AsyncSession, user: User, kind: str, content: str, importance: int = 5,
              valid_until: datetime | None = None, source_msg_id: int | None = None) -> tuple[Memory, bool]:
    """返回 (条目, 是否新建)。内容完全相同的不重复记，只刷新时间。"""
    content = (content or "").strip()[:500]
    if not content:
        raise ValueError("内容不能为空")
    kind = kind if kind in KINDS else "fact"
    existing = (
        await s.execute(
            select(Memory).where(Memory.user_id == user.id, Memory.status == "active", Memory.content == content)
        )
    ).scalar_one_or_none()
    if existing:
        existing.observed_at = utcnow()
        await s.flush()
        return existing, False
    vecs = await embed.embed([content])
    m = Memory(
        user_id=user.id, kind=kind, content=content, importance=max(1, min(10, int(importance or 5))),
        valid_until=valid_until, source_msg_id=source_msg_id, embedding=vecs[0] if vecs else None,
    )
    s.add(m)
    await s.flush()
    return m, True


def _grams(text: str) -> set[str]:
    text = (text or "").lower()
    words = set(re.findall(r"[a-z0-9]+", text))
    cjk = re.sub(r"[^一-鿿]", "", text)
    grams = {cjk[i:i + 2] for i in range(len(cjk) - 1)} | set(cjk if len(cjk) == 1 else [])
    return words | grams


def keyword_score(q: set[str], doc: str) -> float:
    d = _grams(doc)
    if not q or not d:
        return 0.0
    return len(q & d) / math.sqrt(len(q) * len(d))


def _decay(m: Memory, now: datetime) -> float:
    if m.kind != "event":
        return 1.0
    days = max(0.0, (now - (m.observed_at or now)).total_seconds() / 86400)
    return 0.5 ** (days / EVENT_HALF_LIFE_DAYS)


async def search(s: AsyncSession, user: User, query: str, k: int = 5, kind: str | None = None,
                 min_score: float = 0.08) -> list[tuple[Memory, float]]:
    q = (
        select(Memory).where(Memory.user_id == user.id, Memory.status == "active")
        .order_by(Memory.observed_at.desc()).limit(2000)
    )
    if kind:
        q = q.where(Memory.kind == kind)
    rows = (await s.execute(q)).scalars().all()
    if not rows or not (query or "").strip():
        return []
    qg = _grams(query)
    qv = (await embed.embed([query]) or [None])[0]
    now = utcnow()
    scored = []
    for m in rows:
        kw = keyword_score(qg, m.content)
        if qv and m.embedding:
            score = 0.7 * embed.cosine(qv, m.embedding) + 0.3 * kw
        else:
            score = kw
        score *= _decay(m, now)
        if m.valid_until and m.valid_until < now:
            score *= 0.5  # 过期的计划、事件降权
        score *= 0.9 + 0.02 * (m.importance or 5)
        if score >= min_score:
            scored.append((m, score))
    scored.sort(key=lambda x: -x[1])
    return scored[:k]


def render_hits(hits: list[tuple[Memory, float]], tz: str) -> str:
    return "\n".join(
        f"- [m{m.id}] （{KINDS.get(m.kind, '事实')}，{human_time(m.observed_at, tz)}记下）{m.content}" for m, _ in hits
    )


async def search_messages(s: AsyncSession, user: User, query: str, k: int = 8) -> list[dict]:
    """翻过去的聊天：先用两个字的片段粗筛，再按重合度排序。"""
    qg = _grams(query)
    if not qg:
        return []
    probes = sorted(qg, key=len, reverse=True)[:8]
    rows = (
        await s.execute(
            select(Message).where(Message.user_id == user.id, or_(*[Message.text.contains(p) for p in probes]))
            .order_by(Message.id.desc()).limit(500)
        )
    ).scalars().all()
    scored = sorted(((m, keyword_score(qg, m.text)) for m in rows), key=lambda x: -x[1])[:k]
    return [
        {"id": m.id, "who": "用户" if m.role == "user" else "你", "when": human_time(m.created_at, user.timezone),
         "text": m.text[:200]}
        for m, sc in scored if sc > 0
    ]
