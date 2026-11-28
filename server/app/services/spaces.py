"""专属页面（参考 Muse Spaces）：它按用户的话搭一个页面，由若干块组成。

静态块（标题、文字、倒计时、待办、表格、联系人、链接、备注）存在 Space.blocks 里；
live 块（清单、提醒、目标、日子、收藏、文档、钱）只存「取什么」，每次打开时实时取数。
"""

import copy
import re
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Reminder, Space, User
from ..schemas import reminder_out
from ..timeutil import WEEKDAY_CN, iso_local, now_local, utcnow

ICONS = ("home", "travel", "school", "heart", "money", "list", "star", "work", "health")
STATIC = ("heading", "text", "countdown", "checklist", "table", "contacts", "links", "notes")
LIVE = ("list", "reminders", "goal", "dates", "saved", "docs", "money")
MAX_SPACES = 20
MAX_BLOCKS = 30


class SpaceError(Exception):
    pass


def _s(v, n: int) -> str:
    return str(v or "").strip()[:n]


def _next_id(blocks: list[dict], prefix: str, items: list[dict] | None = None) -> str:
    pool = items if items is not None else blocks
    nums = [int(m.group(1)) for x in pool if (m := re.fullmatch(prefix + r"(\d+)", str(x.get("id", ""))))]
    return f"{prefix}{max(nums, default=0) + 1}"


def _clean_block(b: dict, existing: list[dict]) -> dict:
    """把模型给的一块整理成要存的样子；不认识的类型或缺字段抛 SpaceError。"""
    if not isinstance(b, dict):
        raise SpaceError("每一块要是一个对象")
    t = b.get("type")
    out: dict = {"id": _next_id(existing, "b"), "type": t}
    if t in ("heading", "text"):
        out["text"] = _s(b.get("text"), 2000 if t == "text" else 40)
        if not out["text"]:
            raise SpaceError(f"{t} 块要有 text")
    elif t == "countdown":
        try:
            out["date"] = date.fromisoformat(_s(b.get("date"), 10)).isoformat()
        except ValueError:
            raise SpaceError("countdown 的 date 写成 YYYY-MM-DD") from None
        out["title"] = _s(b.get("title"), 30)
    elif t == "checklist":
        out["title"] = _s(b.get("title"), 30)
        items = []
        for x in (b.get("items") or [])[:50]:
            text = _s(x.get("text") if isinstance(x, dict) else x, 100)
            if text:
                items.append({"id": f"i{len(items) + 1}", "text": text,
                              "done": bool(x.get("done")) if isinstance(x, dict) else False})
        out["items"] = items
    elif t == "table":
        cols = [_s(c, 20) for c in (b.get("columns") or [])][:6]
        if not cols:
            raise SpaceError("table 要有 columns")
        out.update(title=_s(b.get("title"), 30), columns=cols,
                   rows=[[_s(c, 60) for c in (r or [])][:len(cols)] for r in (b.get("rows") or [])[:30]])
    elif t == "contacts":
        out.update(title=_s(b.get("title"), 30), items=[
            {"name": _s(x.get("name"), 30), "phone": re.sub(r"[^\d+\-]", "", _s(x.get("phone"), 30)),
             "note": _s(x.get("note"), 60)}
            for x in (b.get("items") or [])[:20] if isinstance(x, dict) and x.get("name")])
    elif t == "links":
        out.update(title=_s(b.get("title"), 30), items=[
            {"title": _s(x.get("title"), 60) or _s(x.get("url"), 60), "url": _s(x.get("url"), 1000)}
            for x in (b.get("items") or [])[:20] if isinstance(x, dict) and re.match(r"^https?://", str(x.get("url", "")))])
    elif t == "notes":
        out.update(title=_s(b.get("title"), 30) or "备注", text=_s(b.get("text"), 2000))
    elif t == "list":
        out.update(title=_s(b.get("title"), 30), list=_s(b.get("list"), 32))
        if not out["list"]:
            raise SpaceError("list 块要写清单名 list")
    elif t in ("reminders", "docs"):
        out.update(title=_s(b.get("title"), 30), keyword=_s(b.get("keyword"), 20))
    elif t == "goal":
        try:
            out["goal_id"] = int(str(b.get("goal_id")).lstrip("gG"))
        except (TypeError, ValueError):
            raise SpaceError("goal 块要有 goal_id") from None
    elif t == "saved":
        out.update(title=_s(b.get("title"), 30), tag=_s(b.get("tag") or b.get("query"), 20))
    elif t in ("dates", "money"):
        out["title"] = _s(b.get("title"), 30)
    else:
        raise SpaceError(f"不认识的块类型：{t}；可用 {', '.join(STATIC + LIVE)}")
    if t in LIVE:
        out["live"] = True
    return out


async def create(s: AsyncSession, user: User, title: str, blocks: list, *, icon: str = "star",
                 description: str = "") -> Space:
    title = _s(title, 40)
    if not title:
        raise SpaceError("页面要有标题")
    n = (await s.execute(select(func.count()).select_from(Space).where(Space.user_id == user.id))).scalar_one()
    if n >= MAX_SPACES:
        raise SpaceError(f"专属页面最多 {MAX_SPACES} 个，先删掉不用的")
    clean: list[dict] = []
    for b in (blocks or [])[:MAX_BLOCKS]:
        clean.append(_clean_block(b, clean))
    if not clean:
        raise SpaceError("页面至少要有一块内容")
    sp = Space(user_id=user.id, title=title, icon=icon if icon in ICONS else "star",
               description=_s(description, 200), blocks=clean)
    s.add(sp)
    await s.flush()
    return sp


def _find(blocks: list[dict], block_id) -> dict:
    b = next((x for x in blocks if x.get("id") == str(block_id)), None)
    if b is None:
        raise SpaceError(f"页面里没有 {block_id} 这一块")
    return b


def update(sp: Space, args: dict) -> list[str]:
    """按模型给的改动改页面。返回改了什么（给活动记录用）。"""
    # 深拷贝：原地改旧的 JSON 对象，SQLAlchemy 可能看不出变化而不写库
    blocks = copy.deepcopy(sp.blocks or [])
    changes = []
    for bid in args.get("remove_block_ids") or []:
        before = len(blocks)
        blocks = [b for b in blocks if b.get("id") != str(bid)]
        if len(blocks) < before:
            changes.append("删了一块")
    for upd in args.get("update_blocks") or []:
        if not isinstance(upd, dict):
            continue
        old = _find(blocks, upd.get("id"))
        merged = {**{k: v for k, v in old.items() if k != "id"}, **{k: v for k, v in upd.items() if k != "id"}}
        new = _clean_block(merged, [b for b in blocks if b is not old])
        new["id"] = old["id"]
        if new["type"] == "checklist" and "items" not in upd:
            new["items"] = old.get("items", [])
        blocks[blocks.index(old)] = new
        changes.append(f"改了「{new.get('title') or new.get('text') or new['type']}」")
    for add in args.get("add_items") or []:
        b = _find(blocks, (add or {}).get("block_id"))
        if b.get("type") != "checklist":
            raise SpaceError("add_items 只能加到 checklist 块")
        for text in (add.get("items") or [])[:20]:
            text = _s(text, 100)
            if text and len(b["items"]) < 50:
                b["items"] = [*b["items"], {"id": _next_id([], "i", b["items"]), "text": text, "done": False}]
                changes.append(f"加了「{text}」")
    for chk in args.get("check") or []:
        b = _find(blocks, (chk or {}).get("block_id"))
        key = str(chk.get("item") or "")
        for it in b.get("items") or []:
            if it.get("id") == key or (key and key in it.get("text", "")):
                it["done"] = bool(chk.get("done", True))
                changes.append(("勾掉了" if it["done"] else "取消了") + f"「{it['text']}」")
                break
    after = args.get("after_block_id")
    for raw in args.get("add_blocks") or []:
        if len(blocks) >= MAX_BLOCKS:
            raise SpaceError(f"一个页面最多 {MAX_BLOCKS} 块")
        nb = _clean_block(raw, blocks)
        pos = next((i + 1 for i, b in enumerate(blocks) if b.get("id") == str(after)), len(blocks)) if after else len(blocks)
        blocks.insert(pos, nb)
        after = nb["id"]
        changes.append(f"加了「{nb.get('title') or nb.get('text') or nb['type']}」")
    for key, n in (("title", 40), ("description", 200)):
        if args.get(key):
            setattr(sp, key, _s(args[key], n))
            changes.append(f"改了{'标题' if key == 'title' else '说明'}")
    if args.get("icon") in ICONS:
        sp.icon = args["icon"]
    sp.blocks = blocks
    sp.updated_at = utcnow()
    return changes


async def _resolve(s: AsyncSession, user: User, b: dict) -> dict:
    from . import docs, goals, money, people, records, saved

    t, out = b.get("type"), dict(b)
    today = now_local(user.timezone).date()
    if t == "countdown":
        d = date.fromisoformat(b["date"])
        out.update(days_left=(d - today).days, date_text=f"{d.month}月{d.day}日（周{WEEKDAY_CN[d.weekday()]}）")
    elif t == "list":
        group = next((g for g in await records.lists_overview(s, user) if g["name"] == b["list"]), None)
        out["items"] = group["items"] if group else []
    elif t == "reminders":
        q = select(Reminder).where(Reminder.user_id == user.id, Reminder.status == "active")
        if b.get("keyword"):
            q = q.where(Reminder.title.contains(b["keyword"]))
        rows = (await s.execute(q.order_by(Reminder.next_fire_at).limit(8))).scalars().all()
        out["items"] = [reminder_out(r) for r in rows]
    elif t == "goal":
        try:
            out["goal"] = await goals.goal_out(s, user, await goals.get_own(s, user, b.get("goal_id")))
        except LookupError:
            out["goal"] = None
    elif t == "dates":
        out["items"] = [{"person_id": p.id, "name": p.name, "label": o["label"], "next_text": o["next_text"],
                         "days_left": o["days_left"], "lunar": o["lunar"]}
                        for p, o in await people.upcoming(s, user, within_days=60, limit=5)]
    elif t == "saved":
        out["items"] = await saved.out_many(s, user, await saved.list_items(s, user, b.get("tag") or "", limit=6))
    elif t == "docs":
        out["items"] = [docs.doc_out(d, user.timezone) for d in await docs.search(s, user, b.get("keyword") or "", limit=6)]
    elif t == "money":
        ov = await money.overview(s, user)
        total = next((x for x in ov["budgets"] if x["category"] == money.TOTAL), None)
        out.update(month_total=ov["total_spent"], budget=total["amount"] if total else None,
                   bills_due=[x for x in ov["bills"] if x["days_left"] <= 14])
    return out


async def space_out(s: AsyncSession, user: User, sp: Space, *, with_blocks: bool = False) -> dict:
    out = {"id": sp.id, "title": sp.title, "icon": sp.icon, "description": sp.description or "", "pinned": sp.pinned,
           "block_count": len(sp.blocks or []), "updated_at": iso_local(sp.updated_at, user.timezone)}
    if with_blocks:
        out["blocks"] = [await _resolve(s, user, b) for b in sp.blocks or []]
    return out


async def list_spaces(s: AsyncSession, user: User) -> list[Space]:
    return list((await s.execute(
        select(Space).where(Space.user_id == user.id).order_by(Space.pinned.desc(), Space.updated_at.desc())
    )).scalars().all())


async def get_own(s: AsyncSession, user: User, space_id) -> Space:
    try:
        sp = await s.get(Space, int(str(space_id).lstrip("spSP")))
    except (TypeError, ValueError):
        sp = None
    if sp is None or sp.user_id != user.id:
        raise SpaceError("找不到这个页面")
    return sp


def describe(sp: Space) -> str:
    """给模型看的页面结构（块 id 和要点），改页面前先看。"""
    lines = [f"[sp{sp.id}] {sp.title}" + (f"：{sp.description}" if sp.description else "")]
    for b in sp.blocks or []:
        t = b.get("type")
        head = b.get("title") or b.get("text", "")[:30] or b.get("list") or b.get("keyword") or ""
        line = f"  - {b['id']} {t}" + (f"「{head}」" if head else "")
        if t == "checklist":
            line += "：" + "；".join(f"{i['id']}{'✓' if i['done'] else ''} {i['text']}" for i in b.get("items", [])[:20])
        elif t == "countdown":
            line += f" {b.get('date')}"
        elif t == "table":
            line += f" 列：{'、'.join(b.get('columns', []))}，{len(b.get('rows', []))} 行"
        lines.append(line)
    return "\n".join(lines)


async def render_for_prompt(s: AsyncSession, user: User) -> str:
    return "\n".join(f"- [sp{sp.id}] {sp.title}（{len(sp.blocks or [])} 块）" for sp in (await list_spaces(s, user))[:10])
