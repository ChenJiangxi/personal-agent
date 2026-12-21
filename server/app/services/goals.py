"""目标和步骤：创建、改进度、给前端和提示用的输出，以及主动检查要问的「很久没进展」的目标。"""

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Goal, GoalStep, User
from ..timeutil import WEEKDAY_CN, iso_local, now_local, utcnow

MAX_ACTIVE = 10
MAX_STEPS = 20


def parse_day(text: str | None) -> str | None:
    """接受 YYYY-MM-DD（或带时间的 ISO），返回 YYYY-MM-DD；空值返回 None；不合法抛 ValueError。"""
    if not text:
        return None
    try:
        return date.fromisoformat(str(text).strip()[:10]).isoformat()
    except ValueError:
        raise ValueError(f"日期要写成 YYYY-MM-DD：{text}") from None


def day_text(day: str | None) -> str:
    if not day:
        return ""
    d = date.fromisoformat(day)
    return f"{d.month}月{d.day}日（周{WEEKDAY_CN[d.weekday()]}）"


def _today(user: User) -> str:
    return now_local(user.timezone).date().isoformat()


async def steps_of(s: AsyncSession, goal_id: int) -> list[GoalStep]:
    return list(
        (await s.execute(select(GoalStep).where(GoalStep.goal_id == goal_id).order_by(GoalStep.position, GoalStep.id)))
        .scalars().all()
    )


def step_out(st: GoalStep, today: str, tz: str) -> dict:
    return {
        "id": st.id, "title": st.title, "due": st.due, "due_text": day_text(st.due),
        "overdue": bool(not st.done and st.due and st.due < today),
        "done": st.done, "done_at": iso_local(st.done_at, tz),
    }


async def goal_out(s: AsyncSession, user: User, g: Goal, *, with_steps: bool = True,
                   steps: list[GoalStep] | None = None) -> dict:
    steps = steps if steps is not None else await steps_of(s, g.id)
    today = _today(user)
    nxt = next((st for st in steps if not st.done), None)
    out = {
        "id": g.id, "title": g.title, "why": g.why or "", "target_date": g.target_date,
        "target_text": day_text(g.target_date), "status": g.status, "checkin_days": g.checkin_days,
        "note": g.note or "", "done": sum(1 for st in steps if st.done), "total": len(steps),
        "next_step": step_out(nxt, today, user.timezone) if nxt else None,
        "created_at": iso_local(g.created_at, user.timezone), "updated_at": iso_local(g.updated_at, user.timezone),
        "finished_at": iso_local(g.finished_at, user.timezone),
    }
    if with_steps:
        out["steps"] = [step_out(st, today, user.timezone) for st in steps]
    return out


async def get_own(s: AsyncSession, user: User, goal_id) -> Goal:
    from ..agent.tools import parse_id

    gid = parse_id(goal_id, "g")
    g = await s.get(Goal, gid) if gid is not None else None
    if g is None or g.user_id != user.id:
        raise LookupError("找不到这个目标")
    return g


async def create(s: AsyncSession, user: User, title: str, *, why: str = "", target_date: str | None = None,
                 steps: list[dict] | None = None, checkin_days: int = 7) -> Goal:
    title = (title or "").strip()
    if not title:
        raise ValueError("目标要有标题")
    active = (
        await s.execute(select(func.count()).select_from(Goal).where(Goal.user_id == user.id, Goal.status == "active"))
    ).scalar_one()
    if active >= MAX_ACTIVE:
        raise ValueError(f"进行中的目标最多 {MAX_ACTIVE} 个，先完成或放弃一个")
    g = Goal(user_id=user.id, title=title[:100], why=(why or "").strip()[:500], target_date=parse_day(target_date),
             checkin_days=max(0, min(30, int(checkin_days if checkin_days is not None else 7))))
    s.add(g)
    await s.flush()
    for i, st in enumerate((steps or [])[:MAX_STEPS]):
        t = (st.get("title") or "").strip() if isinstance(st, dict) else str(st).strip()
        if t:
            s.add(GoalStep(goal_id=g.id, user_id=user.id, title=t[:200], position=i,
                           due=parse_day(st.get("due")) if isinstance(st, dict) else None))
    await s.flush()
    return g


def touch(g: Goal, progressed: bool = False) -> None:
    g.updated_at = utcnow()
    if progressed:
        g.last_progress_at = g.updated_at


def set_status(g: Goal, status: str) -> bool:
    if status not in ("active", "done", "dropped"):
        raise ValueError("status 只能是 active / done / dropped")
    if g.status == status:
        return False
    g.status = status
    g.finished_at = utcnow() if status != "active" else None
    touch(g, progressed=True)
    return True


async def add_step(s: AsyncSession, user: User, g: Goal, title: str, due: str | None = None) -> GoalStep:
    title = (title or "").strip()
    if not title:
        raise ValueError("步骤要有内容")
    steps = await steps_of(s, g.id)
    if len(steps) >= MAX_STEPS:
        raise ValueError(f"一个目标最多 {MAX_STEPS} 步")
    st = GoalStep(goal_id=g.id, user_id=user.id, title=title[:200], due=parse_day(due),
                  position=(steps[-1].position + 1) if steps else 0)
    s.add(st)
    touch(g)
    await s.flush()
    return st


def set_step_done(g: Goal, st: GoalStep, done: bool) -> bool:
    if st.done == done:
        return False
    st.done = done
    st.done_at = utcnow() if done else None
    touch(g, progressed=done)
    return True


async def list_goals(s: AsyncSession, user: User, status: str = "active") -> list[Goal]:
    q = select(Goal).where(Goal.user_id == user.id)
    if status != "all":
        q = q.where(Goal.status == status)
    return list((await s.execute(q.order_by(Goal.status != "active", Goal.updated_at.desc()).limit(50))).scalars().all())


async def board(s: AsyncSession, user: User, limit: int = 5) -> list[dict]:
    """「今天」页用：进行中的目标，下一步截止日期最近的在前，没有截止日期的按最近更新。"""
    outs = [await goal_out(s, user, g, with_steps=False) for g in await list_goals(s, user)]  # 已按最近更新排好
    outs.sort(key=lambda o: (o["next_step"] or {}).get("due") or "9999-99-99")  # 稳定排序，同日期保持最近更新在前
    return outs[:limit]


async def render_for_prompt(s: AsyncSession, user: User) -> str:
    lines = []
    for g in (await list_goals(s, user))[:6]:
        o = await goal_out(s, user, g, with_steps=False)
        line = f"- [g{g.id}] {g.title}（{o['done']}/{o['total']} 步"
        if g.target_date:
            line += f"，目标日期 {o['target_text']}"
        line += "）"
        n = o["next_step"]
        if n:
            line += f" 下一步 [s{n['id']}] {n['title']}"
            if n["due"]:
                line += f"（{n['due_text']}{'，已逾期' if n['overdue'] else ''}）"
        if g.note:
            line += f"；最近进展：{g.note[:60]}"
        lines.append(line)
    return "\n".join(lines)


async def stale(s: AsyncSession, user: User) -> list[tuple[int, str]]:
    """主动检查的信号：很久没进展的目标、逾期的步骤。返回 [(goal_id, 说明)]。问过之后 checkin_days 天内不再问。"""
    now = utcnow()
    today = _today(user)
    out = []
    for g in await list_goals(s, user):
        if not g.checkin_days:
            continue
        gap = timedelta(days=g.checkin_days)
        if g.last_checkin_at and now - g.last_checkin_at < gap:
            continue
        steps = await steps_of(s, g.id)
        overdue = [st for st in steps if not st.done and st.due and st.due < today]
        idle = now - g.last_progress_at >= gap
        if not (overdue or idle):
            continue
        o = await goal_out(s, user, g, with_steps=False, steps=steps)
        why = f"「{overdue[0].title}」{day_text(overdue[0].due)}到期还没完成" if overdue else \
            f"{(now - g.last_progress_at).days} 天没有进展"
        out.append((g.id, f"目标「{g.title}」（{o['done']}/{o['total']} 步）：{why}"))
    return out


async def mark_checked_in(s: AsyncSession, user: User, goal_ids: list[int]) -> None:
    """主动检查考虑过这些目标后调用（不管最后发没发），checkin_days 天内不再拿它们起草，省得每 3 小时重复花一次模型。"""
    for gid in goal_ids:
        g = await s.get(Goal, gid)
        if g is not None and g.user_id == user.id:
            g.last_checkin_at = utcnow()
