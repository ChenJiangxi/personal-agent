"""录音纪要：小程序分段录（每段最长 10 分钟，到点自动接着录下一段），每段录完就上传存成附件；
点「录完了」后排队，后台作业逐段转文字、拼起来，再让模型整理成要点、决定、待办，
存成一份「纪要」文档，待办放进一张确认卡片（用户勾选后设提醒），推一条「纪要好了」。
"""

import json
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Attachment, Message, Proposal, Recording, User
from ..timeutil import WEEKDAY_CN, iso_local, now_local, utcnow

log = logging.getLogger(__name__)

MAX_SEGMENTS = 24  # 最长 4 小时
MAX_SECONDS_PER_SEGMENT = 620

SUMMARY_PROMPT = """下面是一段录音转成的文字（可能是会议、课堂、和别人的谈话、自己口述），可能有识别错的字。
整理成纪要，只输出 JSON：
{{"title": "15 字以内的标题", "points": ["要点，每条一句话，最多 8 条"], "decisions": ["定下来的事，没有就空数组"],
  "todos": [{{"title": "要做的事，动词开头，带上关键信息", "due": "YYYY-MM-DD 或空", "owner": "谁做（我 / 人名 / 空）"}}]}}
今天是 {today}。原文里说的「下周五」「月底」换算成具体日期；说不清的 due 留空。不要编造原文里没有的内容。

录音文字：
{text}"""


def recording_out(r: Recording, tz: str, *, full: bool = False) -> dict:
    secs = r.seconds or 0
    out = {"id": r.id, "title": r.title or "录音", "status": r.status, "seconds": secs,
           "duration_text": f"{secs // 60} 分 {secs % 60} 秒" if secs >= 60 else f"{secs} 秒",
           "segments": len(r.segments or []), "expected_parts": r.expected_parts or 0,
           "created_at": iso_local(r.created_at, tz), "summary": r.summary,
           "doc_id": r.doc_id, "error": r.error or ""}
    if full:
        out["transcript"] = r.transcript or ""
    return out


async def get_own(s: AsyncSession, user: User, rid) -> Recording:
    try:
        r = await s.get(Recording, int(rid))
    except (TypeError, ValueError):
        r = None
    if r is None or r.user_id != user.id:
        raise LookupError("找不到这段录音")
    return r


async def add_segment(s: AsyncSession, user: User, r: Recording, data: bytes, seconds: int,
                      ordinal: int, client_segment_id: str) -> Recording:
    from .. import media

    if r.status != "recording":
        raise ValueError("这段录音已经录完了")
    if ordinal < 1 or ordinal > MAX_SEGMENTS or not client_segment_id:
        raise ValueError("分段编号不完整，请重新上传这一段")
    parts = list(r.segments or [])
    existing = next((x for x in parts if x.get("client_segment_id") == client_segment_id), None)
    if existing is not None:
        if existing.get("ordinal") != ordinal:
            raise ValueError("同一个分段编号对应了不同顺序，请刷新后重试")
        return r  # 网络重试：已经收到的分段不再保存一份
    if ordinal != len(parts) + 1 or any(x.get("ordinal") == ordinal for x in parts):
        raise ValueError("分段顺序不连续，请先补传前一段")
    if len(parts) >= MAX_SEGMENTS:
        raise ValueError("录音太长了（最长 4 小时）")
    if not data:
        raise ValueError("这一段是空的")
    seconds = max(1, min(MAX_SECONDS_PER_SEGMENT, int(seconds or 0)))
    att = await media.save(s, user.id, f"录音-{r.id}-{ordinal}.mp3", data, "audio/mpeg", kind="file")
    r.segments = [*parts, {"attachment_id": att.id, "seconds": seconds,
                           "ordinal": ordinal, "client_segment_id": client_segment_id[:80]}]
    r.seconds = (r.seconds or 0) + seconds
    await s.flush()
    return r


async def validate_complete(s: AsyncSession, user: User, r: Recording) -> None:
    """开始整理前的硬门槛：总数、顺序、归属和原文件都必须完整。"""
    expected = r.expected_parts or 0
    parts = list(r.segments or [])
    if expected < 1 or expected > MAX_SEGMENTS or len(parts) != expected:
        raise ValueError("还有录音分段没有传完整，不能生成不完整纪要")
    ordinals = [x.get("ordinal") for x in parts]
    if ordinals != list(range(1, expected + 1)):
        raise ValueError("录音分段不连续，请先补传缺段")
    for seg in parts:
        att = await s.get(Attachment, seg.get("attachment_id"))
        if att is None or att.user_id != user.id or not att.path or not Path(att.path).is_file():
            raise ValueError("有录音文件不可读，请重新上传缺段后再整理")


async def process(s: AsyncSession, user: User, r: Recording) -> None:
    """转文字 → 整理 → 存文档 → 待办出确认卡片 → 推一条。出错写进 r.error、status=failed。"""
    from .. import media, voice
    from ..agent import llm
    from ..reminders import delivery
    from . import docs, usage

    await validate_complete(s, user, r)
    parts = []
    for i, seg in enumerate(r.segments or []):
        att = await s.get(Attachment, seg.get("attachment_id"))
        data = media.read_bytes(att) if att else None
        if not data:
            raise ValueError(f"第 {i + 1} 段的录音不可读，请先补传")
        text = await voice.transcribe(data, "mp3", timeout=300)
        parts.append(text)
    transcript = "\n".join(p for p in parts if p).strip()
    if len(transcript) < 10:
        raise ValueError("没识别出说话的内容")
    r.transcript = transcript[:200000]
    await s.commit()
    local = now_local(user.timezone)
    raw = await llm.complete([{"role": "user", "content": SUMMARY_PROMPT.format(
        today=f"{local:%Y-%m-%d}（周{WEEKDAY_CN[local.weekday()]}）", text=transcript[:60000])}])
    await usage.add(s, user, 1)
    summary = _loose_json(raw)
    if not isinstance(summary, dict):
        raise ValueError("整理纪要没成功")
    todos = [t for t in summary.get("todos") or [] if isinstance(t, dict) and str(t.get("title") or "").strip()][:12]
    summary = {"points": [str(x)[:200] for x in summary.get("points") or []][:8],
               "decisions": [str(x)[:200] for x in summary.get("decisions") or []][:8],
               "todos": [{"title": str(t["title"]).strip()[:80], "due": str(t.get("due") or "")[:10],
                          "owner": str(t.get("owner") or "")[:12]} for t in todos],
               "title": str(summary.get("title") or "")[:30]}
    r.title = r.title or summary.pop("title") or "录音纪要"
    summary.pop("title", None)
    r.summary = summary
    md = [f"时长 {r.seconds // 60} 分钟", "", "## 要点", *[f"- {x}" for x in summary["points"]]]
    if summary["decisions"]:
        md += ["", "## 定下来的事", *[f"- {x}" for x in summary["decisions"]]]
    if summary["todos"]:
        md += ["", "## 待办", *[f"- {t['title']}" + (f"（{t['due']}）" if t["due"] else "") + (f" · {t['owner']}" if t["owner"] else "")
                               for t in summary["todos"]]]
    md += ["", "## 原文", transcript[:20000]]
    d = await docs.create(s, user, r.title, "\n".join(md), "note", source="recording")
    r.doc_id = d.id
    r.status, r.finished_at, r.error = "done", utcnow(), ""
    actions = []
    mine = [t for t in summary["todos"] if t["owner"] in ("", "我", "空", "自己")]
    if mine:
        from . import records as records_svc

        items = []
        for t in mine[:8]:
            due_iso = None
            if t["due"]:
                try:
                    due_iso = records_svc.parse_due(t["due"], user)
                except ValueError:
                    due_iso = None
            if due_iso:
                items.append({
                    "tool": "add_list_items",
                    "label": f"记进待办：{t['title']}（{due_iso}）",
                    "args": {"list": "待办", "items": [t["title"]], "due": due_iso},
                })
            else:
                items.append({
                    "tool": "add_list_items",
                    "label": f"记进待办：{t['title']}",
                    "args": {"list": "待办", "items": [t["title"]]},
                })
        p = Proposal(user_id=user.id, summary=f"录音「{r.title}」里有 {len(items)} 件要你做的事，要我记下吗？", items=items)
        s.add(p)
        await s.flush()
        from . import proposals

        actions.append({"type": "proposal_created", "proposal": proposals.proposal_out(p, user.timezone)})
    from . import docs as docs_svc

    actions.insert(0, {"type": "doc_saved", "doc": docs_svc.doc_out(d, user.timezone), "updated": False})
    text = f"录音「{r.title}」的纪要好了：{len(summary['points'])} 条要点" + (f"、{len(summary['todos'])} 件待办" if summary["todos"] else "")
    s.add(Message(user_id=user.id, role="assistant", text=text, channel="push", actions=actions))
    await s.commit()
    try:  # 推送失败不影响纪要本身（已经存好了）
        if await delivery.oa_allowed(s, user, "digest"):
            await delivery.send_oa(s, user, text + "\n" + delivery.mp_link("看纪要", f"pages/doc/index?id={d.id}"))
        await s.commit()
    except Exception as e:  # noqa: BLE001
        log.warning("录音 %s 纪要好了但没推出去：%s", r.id, e.__class__.__name__)
        await s.rollback()


def _loose_json(raw: str):
    text = raw or ""
    i = text.find("{")
    if i < 0:
        return None
    try:
        val, _ = json.JSONDecoder().raw_decode(text[i:])
        return val
    except ValueError:
        return None


async def list_for(s: AsyncSession, user: User) -> list[Recording]:
    return list((await s.execute(select(Recording).where(Recording.user_id == user.id)
                                 .order_by(Recording.id.desc()).limit(50))).scalars().all())
