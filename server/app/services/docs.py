"""文档：它替用户写好的东西。正文是简单 Markdown，可以导出成 Word 发给别人。"""

import io
import re

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Document, User
from ..timeutil import iso_local, utcnow

KINDS = {"letter": "信件", "note": "纪要", "plan": "计划", "report": "调研", "form": "表格", "other": "文档"}
MAX_CONTENT = 20000

_MD = re.compile(r"(\*\*|__|^#{1,6}\s*|^\s*[-*]\s+|^\s*\d+[.、]\s+|^---+\s*$)", re.M)


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", _MD.sub("", text or "")).strip()


def words(text: str) -> int:
    """字数：汉字按个数，英文按词数。"""
    t = plain(text)
    return len(re.findall(r"[一-鿿]", t)) + len(re.findall(r"[A-Za-z0-9]+", t))


def doc_out(d: Document, tz: str, *, with_content: bool = False) -> dict:
    out = {
        "id": d.id, "title": d.title, "kind": d.kind, "kind_text": KINDS.get(d.kind, "文档"),
        "preview": plain(d.content)[:80], "words": words(d.content), "source": d.source,
        "created_at": iso_local(d.created_at, tz), "updated_at": iso_local(d.updated_at, tz),
    }
    if with_content:
        out["content"] = d.content
    return out


async def get_own(s: AsyncSession, user: User, doc_id) -> Document:
    try:
        d = await s.get(Document, int(doc_id))
    except (TypeError, ValueError):
        d = None
    if d is None or d.user_id != user.id:
        raise LookupError("找不到这份文档")
    return d


def _clean(title: str, content: str) -> tuple[str, str]:
    title, content = (title or "").strip(), (content or "").strip()
    if not title:
        raise ValueError("文档要有标题")
    if not content:
        raise ValueError("文档没有内容")
    return title[:100], content[:MAX_CONTENT]


async def create(s: AsyncSession, user: User, title: str, content: str, kind: str = "other",
                 source: str = "chat") -> Document:
    title, content = _clean(title, content)
    d = Document(user_id=user.id, title=title, content=content, kind=kind if kind in KINDS else "other", source=source)
    s.add(d)
    await s.flush()
    return d


def update(d: Document, *, title: str | None = None, content: str | None = None, append: str | None = None) -> None:
    if title is not None:
        d.title = _clean(title, "x")[0]
    if content is not None:
        d.content = _clean("x", content)[1]
    if append:
        d.content = (d.content.rstrip() + "\n\n" + append.strip())[:MAX_CONTENT]
    d.updated_at = utcnow()


async def search(s: AsyncSession, user: User, q: str = "", limit: int = 100) -> list[Document]:
    stmt = select(Document).where(Document.user_id == user.id)
    q = (q or "").strip()
    if q:
        like = f"%{q[:50]}%"
        stmt = stmt.where(or_(Document.title.like(like), Document.content.like(like)))
    return list((await s.execute(stmt.order_by(Document.updated_at.desc()).limit(limit))).scalars().all())


# ---------- 导出 Word ----------

def _runs(par, text: str) -> None:
    """**加粗** 拆成几段 run。"""
    for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        if part:
            par.add_run(part).bold = i % 2 == 1


def _east_asia(style, font: str) -> None:
    from docx.oxml.ns import qn

    rpr = style.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(fonts)
    fonts.set(qn("w:eastAsia"), font)


def to_docx(d: Document) -> bytes:
    from docx import Document as Docx
    from docx.shared import Pt

    doc = Docx()
    normal = doc.styles["Normal"]
    normal.font.size = Pt(11)
    _east_asia(normal, "宋体")
    for name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
        _east_asia(doc.styles[name], "黑体")
    doc.add_heading(d.title, level=0)
    for raw in d.content.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if re.match(r"^---+\s*$", line):
            doc.add_paragraph("")
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", line)
        if m:
            doc.add_heading(m.group(2).strip(), level=len(m.group(1)))
            continue
        m = re.match(r"^\s*[-*]\s+(.*)$", line)
        if m:
            _runs(doc.add_paragraph(style="List Bullet"), m.group(1))
            continue
        m = re.match(r"^\s*\d+[.、]\s+(.*)$", line)
        if m:
            _runs(doc.add_paragraph(style="List Number"), m.group(1))
            continue
        _runs(doc.add_paragraph(), line.strip())
    # 《人工智能生成合成内容标识办法》：导出的文字也要带 AI 生成的标识
    mark = doc.add_paragraph()
    run = mark.add_run("本文由 AI 辅助生成，内容请自行核对。")
    run.font.size = Pt(9)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def filename(d: Document) -> str:
    name = re.sub(r'[\\/:*?"<>|\s]+', "_", d.title).strip("_") or "文档"
    return f"{name[:40]}.docx"
