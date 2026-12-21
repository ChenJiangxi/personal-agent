"""记忆：画像（常驻提示、有上限）+ 记忆条目（按相关度检索）+ 聊天记录检索。

检索打分：字面分和意思分取高，配了向量服务再按 0.7 × 向量相似度 + 0.3 × 它合起来，最后乘时间衰减（event 半衰期 30 天）。
- 字面分：中文没有分词，用「字的二元组」重合度；
- 意思分（不靠向量服务）：每条记忆写入时便宜模型配一组检索词（别的叫法、上一级说法、相关场合、涉及的人），
  用户的话里出现了其中几个、和记忆共有几组近义词（synonyms.py）、提到了正文里写到的人，各算一个「对上的意思」，
  对上 1 个 0.4、2 个 0.64、3 个 0.78。「我母亲以前做什么工作」能找到「我妈退休前是语文老师」。

第十四批（记忆与个性化）：
- 来源：每条记忆记下依据的原话（聊天哪句、哪封邮件、哪张图），「它了解的你」页能看到；
- 范围：只和某个专属页面、目标、某个人有关的记忆，聊到那件事时加分，聊别的时减分；
- 用没用过：回答时用到（相关度够高才算）就记一次，页面上写「用过 5 次」，回答下面写「参考了 N 条关于你的记忆」；
- 收起：过期 7 天以上的计划和事件、半年没用到的不重要的事，夜里自动收起（不删，能放回来）。
"""

import asyncio
import contextvars
import json
import math
import re
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..agent import embed
from . import synonyms
from ..models import Memory, Message, ProfileVersion, User, UserProfile
from ..timeutil import human_time, utcnow

CAPS = {"directives": 1500, "core": 2000}
KINDS = {"fact": "事实", "preference": "偏好", "event": "事件", "plan": "计划"}
EVENT_HALF_LIFE_DAYS = 30
SHOW_USED_SCORE = 0.3  # 相关度到这个分才算「这次回答用到了」（太松会把擦边的也算上）
SOURCES = {"chat": "聊天", "review": "聊天", "page": "你自己写的", "email": "邮件", "saved": "收藏", "doc": "文档",
           "journal": "日记", "photo": "图片", "import": "导入"}

# 这一轮对话里：记忆是从哪句话来的（chat.handle 设）、用到了哪些（runner.run 收）
current_source: contextvars.ContextVar[dict | None] = contextvars.ContextVar("memory_source", default=None)
used_now: contextvars.ContextVar[list | None] = contextvars.ContextVar("memory_used", default=None)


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
            line = new if new.startswith("- ") else f"- {new}"
            if line not in lines:
                lines.append(line)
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

STATE_SCAN_MAX = 6000  # 检索时最多比对多少条事实、偏好、计划
EVENT_SCAN_MAX = 2000  # 经历最多比对多少条
EVENT_SCAN_AGE = timedelta(days=180)  # 经历只看最近半年

PIN_IMPORTANCE = 8  # 这么重要的（过敏、忌口、慢性病、在吃的药……）每轮都带进提示，不靠检索碰运气
PIN_MAX = 8


async def pinned(s: AsyncSession, user: User) -> list[Memory]:
    return list((await s.execute(
        select(Memory).where(Memory.user_id == user.id, Memory.status == "active", Memory.importance >= PIN_IMPORTANCE)
        .order_by(Memory.importance.desc(), Memory.observed_at.desc()).limit(PIN_MAX)
    )).scalars())

def memory_out(m: Memory, tz: str, scopes: dict | None = None) -> dict:
    """scopes：{(type, id): 标题}，列表页一次查好传进来；不传就只给类型和编号。"""
    from ..timeutil import iso_local

    scope = None
    if m.scope_type and m.scope_id:
        scope = {"type": m.scope_type, "id": m.scope_id, "title": (scopes or {}).get((m.scope_type, m.scope_id), "")}
    return {
        "id": m.id, "kind": m.kind, "content": m.content, "importance": m.importance,
        "source": m.source or "chat", "source_text": m.source_text or "",
        "source_at_text": human_time(m.created_at, tz), "scope": scope,
        "use_count": m.use_count or 0, "last_used_text": human_time(m.last_used_at, tz) if m.last_used_at else "",
        "status": "archived" if m.status == "archived" else "active", "archived_reason": m.archived_reason or "",
        "created_at": iso_local(m.created_at, tz), "valid_until": iso_local(m.valid_until, tz),
        "valid_from": iso_local(m.valid_from, tz), "invalid_at": iso_local(m.invalid_at, tz),
    }


async def add(s: AsyncSession, user: User, kind: str, content: str, importance: int = 5,
              valid_until: datetime | None = None, source_msg_id: int | None = None, *, source: str | None = None,
              source_text: str | None = None, scope: tuple[str, int] | None = None,
              valid_from: datetime | None = None) -> tuple[Memory, bool]:
    """返回 (条目, 是否新建)。内容完全相同的不重复记，只刷新时间。
    来源没给就取这一轮对话的（current_source）：用户刚说的那句话。"""
    ctx = current_source.get() or {}
    source = source or ctx.get("source") or "chat"
    source_text = source_text if source_text is not None else ctx.get("text", "")
    source_msg_id = source_msg_id or ctx.get("msg_id")
    content = (content or "").strip()[:500]
    if not content:
        raise ValueError("内容不能为空")
    kind = kind if kind in KINDS else "fact"
    existing = (
        await s.execute(
            select(Memory).where(Memory.user_id == user.id, Memory.status == "active", Memory.content == content).limit(1)
        )
    ).scalars().first()
    if existing:
        existing.observed_at = utcnow()
        await s.flush()
        return existing, False
    vecs = await embed.embed([content])
    m = Memory(
        user_id=user.id, kind=kind, content=content, importance=max(1, min(10, int(importance or 5))),
        valid_until=valid_until, valid_from=valid_from, source_msg_id=source_msg_id, embedding=vecs[0] if vecs else None,
        source=source if source in SOURCES else "chat", source_text=(source_text or "").strip()[:120],
        scope_type=scope[0] if scope else "", scope_id=scope[1] if scope else None,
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


async def _mentioned_scopes(s: AsyncSession, user: User, query: str) -> set[tuple[str, int]]:
    """这句话提到了哪些专属页面、目标、人（按标题、名字、别名）。"""
    from ..models import Goal, Person, Space

    q = query or ""
    out: set[tuple[str, int]] = set()
    for model, kind, field in ((Space, "space", "title"), (Goal, "goal", "title"), (Person, "person", "name")):
        rows = (await s.execute(select(model).where(model.user_id == user.id).limit(200))).scalars().all()
        for r in rows:
            names = [getattr(r, field) or ""] + list(getattr(r, "aliases", None) or [])
            if any(n and len(n) >= 2 and n in q for n in names):
                out.add((kind, r.id))
    return out


async def search(s: AsyncSession, user: User, query: str, k: int = 5, kind: str | None = None,
                 min_score: float = 0.08, past: bool = False, track: bool = True) -> list[tuple[Memory, float]]:
    """past=True：只找已经不再成立的旧记忆（用户问「以前」「原来」时用）。
    track=False：内部比对用（写入时找候选），不算「这次回答用到了」。"""
    cond = (Memory.status == "superseded") & Memory.invalid_at.is_not(None) if past else (Memory.status == "active")
    # 事实、偏好、计划记的是「现在的状态」，旧的会作废，条数有限：全部参与比对（原来只看最近 2000 条，
    # 用久了的人最早记的「妈妈对青霉素过敏」就再也找不到）。经历（event）只增不减，只看最近半年；更早的走以前的对话和日记
    base = select(Memory).where(Memory.user_id == user.id, cond)
    if kind:
        base = base.where(Memory.kind == kind)
    rows = list((await s.execute(base.where(Memory.kind != "event")
                                 .order_by(Memory.observed_at.desc()).limit(STATE_SCAN_MAX))).scalars().all())
    if kind in (None, "event"):
        rows += (await s.execute(base.where(Memory.kind == "event", Memory.observed_at >= utcnow() - EVENT_SCAN_AGE)
                                 .order_by(Memory.observed_at.desc()).limit(EVENT_SCAN_MAX))).scalars().all()
    if not rows or not (query or "").strip():
        return []
    qg = _grams(query)
    qv = (await embed.embed([query]) or [None])[0]
    now = utcnow()
    mentioned = await _mentioned_scopes(s, user, query)
    names = await _mentioned_names(s, user, query)
    # 逐条算关键词和向量相似度是纯 CPU 活（最多 2000 条），放线程里，不卡住事件循环上的提醒和别人的聊天
    scored = await asyncio.to_thread(_score_all, rows, qg, qv, now, mentioned, min_score, names, query.lower())
    scored.sort(key=lambda x: -x[1])
    hits = scored[:k]
    # 没配向量模型时只有关键词分，数值整体偏低，门槛跟着降
    if track and not past:
        note_used([m for m, sc in hits if sc >= (SHOW_USED_SCORE if qv else SHOW_USED_SCORE * 0.6)])
    return hits


async def _mentioned_names(s: AsyncSession, user: User, query: str) -> list[str]:
    """这句话提到的身边人（按名字、关系、别名找，和提示里「提到的人」同一套）的各种叫法：正文里写到这个人的记忆加分。"""
    from . import people

    out = []
    for p in await people.mentioned(s, user, query or ""):
        out += [n for n in [p.name or "", p.relation or ""] + list(p.aliases or []) if len(n) >= 2]
    return out


def meaning_hits(query: str, qgroups: set[int], m: Memory, names=()) -> set:
    """用户的话和这条记忆对上了哪些意思：检索词出现在话里、共有的近义词组、话里提到而正文写到的人。
    检索词正好是近义词表里的词时按整组算，不和近义词组重复计。"""
    words = (m.keywords or "").split()
    hits: set = set()
    for w in words:
        if w in query:
            g = synonyms.group_of(w)
            hits.add(("g", g) if g is not None else ("w", w))
    if qgroups:
        hits |= {("g", g) for g in synonyms.groups_in(f"{m.content} {m.keywords or ''}") & qgroups}
    if names and any(n in (m.content or "") or n in words for n in names):
        hits.add(("person",))
    return hits


def _score_all(rows, qg, qv, now, mentioned, min_score, names=(), query="") -> list[tuple[Memory, float]]:
    scored = []
    qgroups = synonyms.groups_in(query)
    for m in rows:
        lex = keyword_score(qg, m.content)
        n = len(meaning_hits(query, qgroups, m, names)) if query else 0
        text = max(lex, 0.4 * lex + 0.6 * (1 - 0.6 ** n))  # 字面分和意思分取高
        if qv and m.embedding:
            score = 0.7 * embed.cosine(qv, m.embedding) + 0.3 * text
        else:
            score = text
        score *= _decay(m, now)
        if m.valid_until and m.valid_until < now:
            score *= 0.5  # 过期的计划、事件降权
        score *= 0.9 + 0.02 * (m.importance or 5)
        score *= 1 + 0.03 * min(m.use_count or 0, 5)  # 常被用到的略往前
        if m.scope_type and m.scope_id:
            # 只和某件事有关的：聊到那件事加分，聊别的减分
            score *= 1.3 if (m.scope_type, m.scope_id) in mentioned else 0.7
        if score >= min_score:
            scored.append((m, score))
    return scored


def note_used(rows: list[Memory]) -> None:
    """记下这一轮用到的记忆（相关度够高的），回答结束时一起算次数、给前端看。"""
    bucket = used_now.get()
    if bucket is None:
        return
    for m in rows:
        if all(x["id"] != m.id for x in bucket):
            bucket.append({"id": m.id, "content": m.content[:80]})


async def flush_used(s: AsyncSession, user: User, items: list[dict]) -> None:
    ids = [x["id"] for x in items]
    if ids:
        await s.execute(update(Memory).where(Memory.user_id == user.id, Memory.id.in_(ids))
                        .values(use_count=Memory.use_count + 1, last_used_at=utcnow()))


async def archive_stale(s: AsyncSession) -> int:
    """夜里收起：过期 7 天以上的计划和事件；半年前记的、不重要（≤4）、半年没用到的事。不删，能放回来。"""
    now = utcnow()
    n = 0
    r = await s.execute(update(Memory).where(
        Memory.status == "active", Memory.kind.in_(("plan", "event")), Memory.valid_until.is_not(None),
        Memory.valid_until < now - timedelta(days=7))
        .values(status="archived", archived_reason="过期了"))
    n += r.rowcount or 0
    # 「很久没用到」：半年前记的、半年里没再提起（observed_at 是最近一次又说到的时间）、回答也没用到
    old = now - timedelta(days=180)
    r = await s.execute(update(Memory).where(
        Memory.status == "active", Memory.importance <= 4, Memory.created_at < old,
        or_(Memory.observed_at.is_(None), Memory.observed_at < old),
        or_(Memory.last_used_at.is_(None), Memory.last_used_at < old))
        .values(status="archived", archived_reason="很久没用到"))
    n += r.rowcount or 0
    return n


async def scope_titles(s: AsyncSession, user: User, rows: list[Memory]) -> dict:
    from ..models import Goal, Person, Space

    want: dict[str, set[int]] = {}
    for m in rows:
        if m.scope_type and m.scope_id:
            want.setdefault(m.scope_type, set()).add(m.scope_id)
    out = {}
    for kind, model, field in (("space", Space, "title"), ("goal", Goal, "title"), ("person", Person, "name")):
        if want.get(kind):
            for r in (await s.execute(select(model).where(model.user_id == user.id, model.id.in_(want[kind])))).scalars():
                out[(kind, r.id)] = getattr(r, field)
    return out


async def resolve_scope(s: AsyncSession, user: User, about: dict | None) -> tuple[str, int] | None:
    """工具参数 about：{"type": space|goal|person, "name": "搬家"} → (类型, 编号)；找不到返回 None。"""
    from ..models import Goal, Person, Space
    from . import people

    if not isinstance(about, dict) or about.get("type") not in ("space", "goal", "person"):
        return None
    name = str(about.get("name") or "").strip()
    if not name:
        return None
    if about["type"] == "person":
        p = await people.find_by_name(s, user, name)
        return ("person", p.id) if p else None
    model = Space if about["type"] == "space" else Goal
    rows = (await s.execute(select(model).where(model.user_id == user.id))).scalars().all()
    hit = next((r for r in rows if r.title == name), None) or next((r for r in rows if name in r.title or r.title in name), None)
    return (about["type"], hit.id) if hit else None


def render_hits(hits: list[tuple[Memory, float]], tz: str) -> str:
    def when(m: Memory) -> str:
        t = f"{human_time(m.observed_at, tz)}记下"
        if m.valid_from:
            t += f"，{human_time(m.valid_from, tz)}起"
        if m.invalid_at:
            t += f"，{human_time(m.invalid_at, tz)}起不再成立"
        return t

    return "\n".join(f"- [m{m.id}] （{KINDS.get(m.kind, '事实')}，{when(m)}）{m.content}" for m, _ in hits)


# ---------- 写进去时：配检索词，判断和已有的重复还是矛盾（矛盾的处理参考 Graphiti 的做法） ----------

KEYWORDS_RULE = """检索词：以后用户可能用哪些词说到这件事，你要凭这些词把它找回来。写别的叫法和同义词（老婆、爱人、媳妇），\
上一级的说法（芒果→水果，字节→公司、工作），会用到它的场合（对海鲜过敏→日料、火锅、点菜），涉及的人的称呼和名字，\
原文里最关键的一两个词也可以写。6 到 12 个，每个 2 到 6 个字，用空格隔开。\
不写「用户」「喜欢」「生活」「信息」这类放在哪条记忆上都行的词。"""

KEYWORDS_ONLY_PROMPT = """下面是刚记下的一条关于用户的记忆。只输出 JSON：{{"keywords": "词 词 词"}}

""" + KEYWORDS_RULE + """

新记的：{new}
"""

RESOLVE_PROMPT = """下面是刚记下的一条关于用户的记忆，和几条已有的记忆。做两件事，只输出 JSON：
{{"keywords": "词 词 词", "duplicates": [编号], "contradicts": [编号]}}

一、""" + KEYWORDS_RULE + """

二、判断已有的里哪些和新的「说的是同一件事」、哪些和新的「矛盾」：
- 重复：意思相同，只是说法不同。
- 矛盾：两条不可能现在同时成立，比如「喜欢喝美式」和「现在改喝拿铁了」、「住在杭州」和「搬到深圳了」、「在 A 公司上班」和「换到 B 公司了」。
- 不算矛盾：一次性的事不推翻长期的事（「今天吃了日料」不推翻「爱吃火锅」）；事情有了进展不推翻原来的事实；说的是不同的人或不同的事。
- 拿不准就不算。

新记的：{new}

已有的：
{old}
"""


KEYWORD_STOP = {"用户", "喜欢", "生活", "信息", "记录", "记忆", "事情", "东西", "情况", "问题", "相关", "个人",
                "日常", "自己", "偏好", "事实", "计划", "事件", "时间", "今天", "最近", "习惯", "爱好"}


def clean_keywords(raw) -> str:
    """模型给的检索词：拆开、去掉太泛的和太长太短的、去重，最多 12 个，空格连起来。"""
    if isinstance(raw, list):
        raw = " ".join(str(x) for x in raw)
    out: list[str] = []
    for w in re.split(r"[\s,，、;；/|]+", str(raw or "").lower()):
        w = w.strip("「」『』\"'()（）.。:：")
        if 2 <= len(w) <= 8 and w not in KEYWORD_STOP and w not in out:
            out.append(w)
    return " ".join(out[:12])


def _json(raw: str) -> dict:
    mt = re.search(r"\{.*\}", raw or "", re.S)
    try:
        v = json.loads(mt.group(0)) if mt else {}
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


async def resolve(s: AsyncSession, user: User, m: Memory) -> dict:
    """新记的 m：配检索词；再和已有记忆比，重复的不再新增（m 作废，旧的刷新时间、补上检索词），
    矛盾的旧条标成不再成立（不删，能查以前）。一次便宜模型调用做完。
    候选：同一个人 / 同一件事名下的，加上意思最接近的几条。返回 {"duplicate_of": id | None, "invalidated": [id]}。"""
    from ..agent import llm
    from . import usage

    out = {"duplicate_of": None, "invalidated": []}
    cands: dict[int, Memory] = {}
    if m.scope_type and m.scope_id:
        for x in (await s.execute(select(Memory).where(
                Memory.user_id == user.id, Memory.status == "active", Memory.scope_type == m.scope_type,
                Memory.scope_id == m.scope_id, Memory.id != m.id).limit(15))).scalars().all():
            cands[x.id] = x
    for x, _sc in await search(s, user, m.content, k=8, min_score=0.05, track=False):
        if x.id != m.id:
            cands.setdefault(x.id, x)
    olds = list(cands.values())[:15]
    tz = user.timezone
    old_text = "\n".join(f"{i}. （{KINDS.get(x.kind, '事实')}，{human_time(x.observed_at, tz)}记下）{x.content}"
                         for i, x in enumerate(olds))  # 给模型看编号，不看真实 id，免得编出不存在的
    prompt = (RESOLVE_PROMPT.format(new=m.content, old=old_text) if olds
              else KEYWORDS_ONLY_PROMPT.format(new=m.content))
    try:
        raw = await asyncio.wait_for(llm.complete([{"role": "user", "content": prompt}], model=llm.cheap_model()),
                                     timeout=15)
        await usage.add(s, user, 1)
    except Exception:  # noqa: BLE001  判断不了就先留着：检索词夜里补，重复和矛盾夜间整理兜底
        return out
    ops = _json(raw)
    m.keywords = clean_keywords(ops.get("keywords")) or None
    pick = lambda key: [olds[i] for i in ops.get(key) or [] if isinstance(i, int) and 0 <= i < len(olds)]  # noqa: E731
    dup = pick("duplicates")
    if dup:
        keep = dup[0]
        keep.observed_at = m.observed_at or utcnow()
        keep.importance = max(keep.importance or 5, m.importance or 5)
        keep.keywords = merge_keywords(keep.keywords, m.keywords)
        m.status, m.superseded_by = "superseded", keep.id
        out["duplicate_of"] = keep.id
        await s.flush()
        return out
    since = m.valid_from or m.observed_at or utcnow()
    for x in pick("contradicts"):
        x.status, x.superseded_by, x.invalid_at = "superseded", m.id, since
        out["invalidated"].append(x.id)
    await s.flush()
    return out


def merge_keywords(*parts: str | None) -> str | None:
    words: list[str] = []
    for p in parts:
        words += [w for w in (p or "").split() if w not in words]
    return " ".join(words[:16]) or None


BACKFILL_PROMPT = """下面是关于用户的几条记忆，给每条写检索词。只输出 JSON，键是编号：{{"0": "词 词 词", "1": "词 词 词"}}

""" + KEYWORDS_RULE + """

{items}
"""


async def backfill_keywords(s: AsyncSession, user: User, limit: int = 100) -> int:
    """还没有检索词的记忆（加这项以前记的、当时模型没回上的）补上，夜里跑。每批 20 条一次便宜模型调用。
    已经不成立的旧记忆也补：用户问「以前」时要找得到。"""
    from ..agent import llm
    from . import usage

    rows = (await s.execute(select(Memory).where(
        Memory.user_id == user.id, Memory.keywords.is_(None),
        or_(Memory.status == "active", (Memory.status == "superseded") & Memory.invalid_at.is_not(None)))
        .order_by(Memory.importance.desc(), Memory.id.desc()).limit(limit))).scalars().all()
    n = 0
    for i in range(0, len(rows), 20):
        batch = rows[i:i + 20]
        items = "\n".join(f"{j}. {m.content}" for j, m in enumerate(batch))
        try:
            raw = await asyncio.wait_for(llm.complete([{"role": "user", "content": BACKFILL_PROMPT.format(items=items)}],
                                                      model=llm.cheap_model()), timeout=60)
            await usage.add(s, user, 1)
        except Exception:  # noqa: BLE001  明晚再补
            break
        got = _json(raw)
        for j, m in enumerate(batch):
            kw = clean_keywords(got.get(str(j)))
            if kw:
                m.keywords = kw
                n += 1
        await s.commit()
    return n


async def backfill_embeddings(s: AsyncSession, user: User, limit: int = 200) -> int:
    """配上向量服务以前记的、或当时向量化失败的记忆，补算向量（夜里跑）。一次最多 limit 条，每批 10 条。"""
    if not embed.available():
        return 0
    rows = (await s.execute(select(Memory).where(
        Memory.user_id == user.id, Memory.status == "active", Memory.embedding.is_(None)).limit(limit))).scalars().all()
    n = 0
    for i in range(0, len(rows), 10):
        batch = rows[i:i + 10]
        vecs = await embed.embed([m.content for m in batch])
        if not vecs:
            break
        for m, v in zip(batch, vecs):
            m.embedding = v
            n += 1
        await s.commit()
    return n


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
