"""夜间整理：用户当地时间 03:00，对当天活跃的用户合并重复记忆、合并重复未完成待办、标记过时的、精简画像。

模型只返回操作（JSON），应用前校验：记忆一次最多动 25% 的条目、画像不超上限；改画像前存快照。
"""

import json
import logging
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ListItem, Memory, User
from ..services import memory, records, skills
from ..timeutil import utcnow
from . import embed, llm

log = logging.getLogger(__name__)
MAX_CHANGE_RATIO = 0.25

PROMPT = """你在夜里帮一个私人助理整理它对用户的记忆和未完成待办清单。只输出一个 JSON 对象，不要别的文字：

{{
  "merge": [{{"ids": [3, 8], "kind": "preference", "content": "合并后的一句话"}}],
  "supersede": [{{"id": 5, "reason": "被 12 号取代"}}],
  "remove": [{{"id": 7, "reason": "一次性的小事，已经过去"}}],
  "merge_todos": [{{"ids": [11, 13, 19], "content": "合并后保留的一句话", "list": "待办", "due": "2026-12-15"}}],
  "profile": {{"directives": "（可选）精简后的完整画像这一段", "core": "（可选）"}}
}}

规则：
- 记忆只合并说的是同一件事的条目；保留更新、更具体的说法。
- 已经过去且以后用不上的计划、事件可以 remove；和别的条目矛盾、且明显旧的用 supersede。
- 单次最多改动总条数的 1/4（优先清理最旧、已过期的一次性事件或计划），其余留待后续夜晚继续整理。
- 未完成待办清单只在多条明显是同一件事（如重复记录、大小写差异或同一任务的更具体说法）时放入 merge_todos；保留更具体、更新的说法；日期保留最具体/最早的有效 YYYY-MM-DD（无日期则省略 due）；清单名不要用「今天 / 这几天」等时间词；不同事或不同阶段的任务不要合并。
- 画像在当前为空但记忆条目里已有明确长期事实/偏好（如所在城市、职业方向、明确做事要求）时，可提炼写入；已有内容时只在明显冗长、重复或过时时精简；给就给完整的一段，每行以「- 」开头，directives ≤1500 字，core ≤2000 字。
- 拿不准的不动。没什么要整理的就输出 {{}}。

当前画像：
{profile}

记忆条目（id、类型、记下时间、内容）：
{entries}

未完成待办清单（id、清单名、日期、内容）：
{todos}
"""


RECENT_N = 200
OLDER_N = 100
ROTATE_DAYS = 7


def _parse(text: str) -> dict:
    s = (text or "").strip()
    dec = json.JSONDecoder()
    for i, ch in enumerate(s):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(s, i)
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                continue
    return {}


def _int_id(val) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    s = str(val or "").strip().strip("[]").lstrip("lLmM")
    return int(s) if s.isdigit() else None


async def consolidate(s: AsyncSession, user: User) -> dict:
    # 最近的 200 条，加上更早的一份：更早的按编号分成 7 份，每晚轮一份（最多 100 条），一周轮完。
    # 原来固定取编号最小的 300 条：记忆一多，最近记的永远轮不到整理
    active = (Memory.user_id == user.id) & (Memory.status == "active")
    recent = (await s.execute(select(Memory).where(active).order_by(Memory.observed_at.desc()).limit(RECENT_N))).scalars().all()
    turn = utcnow().date().toordinal() % ROTATE_DAYS
    older = (await s.execute(select(Memory).where(active, Memory.id.not_in([m.id for m in recent] or [0]),
                                                  Memory.id % ROTATE_DAYS == turn)
                             .order_by(Memory.importance.desc(), Memory.id).limit(OLDER_N))).scalars().all()
    rows = sorted([*recent, *older], key=lambda m: m.id)
    open_todos = (
        await s.execute(
            select(ListItem)
            .where(ListItem.user_id == user.id, ListItem.shared_list_id.is_(None), ListItem.done.is_(False))
            .order_by(ListItem.due.is_(None), ListItem.due, ListItem.created_at, ListItem.id)
            .limit(80)
        )
    ).scalars().all()
    profile = await memory.get_profile(s, user)
    done = {"merged": 0, "superseded": 0, "removed": 0, "merged_todos": 0, "profile": False}
    if len(rows) < 2 and len(open_todos) < 2 and not ((profile.directives or "").strip() or (profile.core or "").strip()):
        await skills.curate(s, user)
        await s.commit()
        return done
    entries = "\n".join(f"{m.id} | {m.kind} | {m.observed_at:%Y-%m-%d} | {m.content}" for m in rows) or "（无）"
    todos = "\n".join(f"{t.id} | {t.list_name} | {t.due or '无日期'} | {t.content}" for t in open_todos) or "（无）"
    await s.commit()  # get_profile 可能刚建了画像：调模型前先提交，别占着写锁等模型
    raw = await llm.complete(
        [{"role": "user", "content": PROMPT.format(profile=memory.render_profile(profile), entries=entries, todos=todos)}],
        model=llm.cheap_model(),
    )
    from ..services import usage

    await usage.add(s, user, 1)
    await s.commit()  # 先落库用量，避免后续 embed 期间持有 SQLite 写锁
    ops = _parse(raw)
    by_id = {m.id: m for m in rows}
    todo_by_id = {t.id: t for t in open_todos}
    merges = [g for g in (ops.get("merge") or []) if isinstance(g, dict)]
    supersedes = [o for o in (ops.get("supersede") or []) if isinstance(o, dict)]
    removes = [o for o in (ops.get("remove") or []) if isinstance(o, dict)]
    touched = set()
    for g in merges:
        touched |= {i for x in (g.get("ids") or []) if (i := _int_id(x)) in by_id}
    touched |= {i for o in supersedes + removes if (i := _int_id(o.get("id"))) in by_id}
    limit = max(2, int(len(rows) * MAX_CHANGE_RATIO))
    if rows and len(touched) > limit:
        kept_ids: set[int] = set()
        kept_removes: list[dict] = []
        kept_supersedes: list[dict] = []
        kept_merges: list[dict] = []
        # 优先清理最旧的 remove / supersede，再执行可完整装入预算的 merge，避免存量超限后永久死锁
        def _age_key(o: dict):
            i = _int_id(o.get("id"))
            m = by_id.get(i) if i is not None else None
            return (m.observed_at if (m and m.observed_at) else utcnow(), i or 0)

        for o in sorted(removes, key=_age_key):
            i = _int_id(o.get("id"))
            if i in by_id and i not in kept_ids and len(kept_ids) + 1 <= limit:
                kept_ids.add(i)
                kept_removes.append(o)
        for o in sorted(supersedes, key=_age_key):
            i = _int_id(o.get("id"))
            if i in by_id and i not in kept_ids and len(kept_ids) + 1 <= limit:
                kept_ids.add(i)
                kept_supersedes.append(o)
        for g in merges:
            gids = list(dict.fromkeys(i for x in (g.get("ids") or []) if (i := _int_id(x)) in by_id and i not in kept_ids))
            if len(gids) >= 2 and len(kept_ids) + len(gids) <= limit:
                kept_ids.update(gids)
                kept_merges.append(g)
        log.info("用户 %s 夜间整理想改 %s/%s 条，按单次上限截取 %s 条执行", user.id, len(touched), len(rows), len(kept_ids))
        merges, supersedes, removes = kept_merges, kept_supersedes, kept_removes
    for g in merges:
        ids = [i for x in (g.get("ids") or []) if (i := _int_id(x)) in by_id and by_id[i].status == "active"]
        content = (g.get("content") or "").strip()
        if len(ids) < 2 or not content:
            continue
        vec = await embed.embed([content])
        olds = [by_id[i] for i in ids]
        first = min(olds, key=lambda m: m.created_at)
        scopes = {(m.scope_type, m.scope_id) for m in olds}
        scope = scopes.pop() if len(scopes) == 1 else ("", None)  # 都属于同一件事才保留范围
        used = [m.last_used_at for m in olds if m.last_used_at]
        untils = [m.valid_until for m in olds]
        kind_raw = g.get("kind")
        kind = kind_raw if kind_raw in memory.KINDS else first.kind
        # 合并出的新条目沿用来源（最早那条的原话）、范围、用过的次数，记忆页上不会凭空变成「来历不明」
        new = Memory(user_id=user.id, kind=kind, content=content[:500],
                     importance=max(m.importance for m in olds), embedding=vec[0] if vec else None,
                     keywords=memory.merge_keywords(*(m.keywords for m in olds)),
                     source=first.source or "chat", source_text=first.source_text or "", source_msg_id=first.source_msg_id,
                     scope_type=scope[0], scope_id=scope[1], use_count=sum(m.use_count or 0 for m in olds),
                     last_used_at=max(used) if used else None,
                     valid_until=None if any(u is None for u in untils) else max(untils),
                     observed_at=max((m.observed_at for m in olds if m.observed_at), default=utcnow()))
        s.add(new)
        await s.flush()
        for i in ids:
            by_id[i].status, by_id[i].superseded_by = "superseded", new.id
        await s.commit()
        done["merged"] += 1
    for o in supersedes:
        m = by_id.get(_int_id(o.get("id")))
        if m and m.status == "active":
            m.status = "superseded"
            m.invalid_at = utcnow()  # 以前成立、现在不成立：用户问「以前」时还找得到
            done["superseded"] += 1
    for o in removes:
        m = by_id.get(_int_id(o.get("id")))
        if m and m.status == "active":
            m.status = "superseded"  # 不真删，留着可查
            done["removed"] += 1
    merged_todo_ids: set[int] = set()
    todo_groups = [g for g in (ops.get("merge_todos") or []) if isinstance(g, dict)]
    todo_touched = {i for g in todo_groups for x in (g.get("ids") or []) if (i := _int_id(x)) in todo_by_id}
    if open_todos and len(todo_touched) > max(4, len(open_todos) // 2 + 1):
        log.warning("用户 %s 夜间整理想合并 %s/%s 条待办，超过上限，跳过待办合并", user.id, len(todo_touched), len(open_todos))
        todo_groups = []
    for g in todo_groups:
        ids = [i for x in (g.get("ids") or []) if (i := _int_id(x)) in todo_by_id and i not in merged_todo_ids]
        content = (g.get("content") or "").strip()
        if len(ids) < 2 or not content:
            continue
        kwargs: dict = {}
        if g.get("list"):
            kwargs["list_name"] = str(g["list"])
        if g.get("due"):
            kwargs["due"] = str(g["due"])
        try:
            await records.merge_items(s, user, ids, content=content, **kwargs)
            merged_todo_ids.update(ids)
            done["merged_todos"] += 1
        except ValueError as e:
            log.warning("用户 %s 夜间整理合并待办 %s 失败：%s", user.id, ids, e)
    prof_ops = ops.get("profile")
    if isinstance(prof_ops, dict):
        for section, text in prof_ops.items():
            if section in memory.CAPS and isinstance(text, str) and text.strip():
                try:
                    await memory.update_profile(s, user, section, full_text=text, reason="nightly")
                    done["profile"] = True
                except (memory.CapExceeded, ValueError) as e:
                    log.warning("用户 %s 夜间整理画像不合格，跳过：%s", user.id, e)
    await skills.curate(s, user)
    await s.commit()
    return done
