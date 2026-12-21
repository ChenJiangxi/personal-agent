"""技能：内置的做事流程（app/skills/*.md）+ 从用户习惯里学来的流程（user_skills）。

提示里只放名字和一句描述；需要时 skill_view 加载全文。夜间整理时给技能打标：
14 天没用 → stale，30 天没用 → archived（内置技能不归档）。
"""

import re
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User, UserSkill
from ..timeutil import iso_local, utcnow

SKILL_DIR = Path(__file__).resolve().parent.parent / "skills"


@lru_cache
def builtins() -> dict[str, dict]:
    out = {}
    for f in sorted(SKILL_DIR.glob("*.md")):
        text = f.read_text(encoding="utf-8")
        m = re.match(r"---\s*\nname:\s*(.+)\ndescription:\s*(.+)\n---\s*\n(.*)", text, re.S)
        if m:
            out[m.group(1).strip()] = {"name": m.group(1).strip(), "description": m.group(2).strip(),
                                       "body": m.group(3).strip()}
    return out


async def _row(s: AsyncSession, user: User, name: str) -> UserSkill | None:
    return (
        await s.execute(select(UserSkill).where(UserSkill.user_id == user.id, UserSkill.name == name))
    ).scalar_one_or_none()


async def catalog(s: AsyncSession, user: User) -> list[dict]:
    rows = {r.name: r for r in (await s.execute(
        select(UserSkill).where(UserSkill.user_id == user.id).order_by(UserSkill.id)
    )).scalars()}
    out = []
    for name, b in builtins().items():
        r = rows.get(name)
        out.append({"name": name, "description": b["description"], "builtin": True,
                    "use_count": r.use_count if r else 0, "last_used_at": iso_local(r.last_used_at if r else None, user.timezone)})
    for r in rows.values():
        if r.builtin or r.state == "archived":
            continue
        out.append({"name": r.name, "description": r.description, "builtin": False, "use_count": r.use_count,
                    "last_used_at": iso_local(r.last_used_at, user.timezone)})
    return out


async def render_for_prompt(s: AsyncSession, user: User) -> str:
    return "\n".join(f"- {c['name']}：{c['description']}{'' if c['builtin'] else '（从用户习惯里学来的）'}"
                     for c in await catalog(s, user))


async def view(s: AsyncSession, user: User, name: str) -> str:
    name = (name or "").strip()
    r = await _row(s, user, name)
    b = builtins().get(name)
    if b is None and (r is None or r.builtin or r.state == "archived"):
        raise ValueError(f"没有「{name}」这个技能")
    if r is None:
        r = UserSkill(user_id=user.id, name=name, description=b["description"], builtin=True)
        s.add(r)
    r.use_count += 1
    r.last_used_at = utcnow()
    if r.state == "stale":
        r.state = "active"
    await s.flush()
    return b["body"] if b else r.body_md


async def save(s: AsyncSession, user: User, name: str, description: str, body: str) -> UserSkill:
    name = (name or "").strip()[:32]
    if not name or not (body or "").strip():
        raise ValueError("技能要有名字和步骤")
    if name in builtins():
        raise ValueError("和内置技能重名了，换个名字")
    r = await _row(s, user, name)
    if r is None:
        r = UserSkill(user_id=user.id, name=name)
        s.add(r)
    r.description = (description or "").strip()[:120]
    r.body_md = body.strip()[:4000]
    r.state = "active"
    await s.flush()
    return r


async def curate(s: AsyncSession, user: User) -> None:
    now = utcnow()
    rows = (
        await s.execute(select(UserSkill).where(UserSkill.user_id == user.id, UserSkill.builtin.is_(False)))
    ).scalars().all()
    for r in rows:
        last = r.last_used_at or r.created_at
        if r.state != "archived" and now - last > timedelta(days=30):
            r.state = "archived"
        elif r.state == "active" and now - last > timedelta(days=14):
            r.state = "stale"
    await s.flush()
