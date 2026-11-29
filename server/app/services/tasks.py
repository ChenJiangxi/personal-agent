"""后台任务：排队 → 引擎取出来跑（只读工具、步数上限更高）→ 推送结果卡片。"""

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Task, User
from ..timeutil import iso_local


def _elapsed(t: Task) -> str:
    from ..timeutil import utcnow

    if not t.started_at:
        return ""
    sec = int(((t.finished_at or utcnow()) - t.started_at).total_seconds())
    return f"{sec // 60} 分 {sec % 60} 秒" if sec >= 60 else f"{sec} 秒"


def task_out(t: Task, tz: str, *, full: bool = False) -> dict:
    """full=False（列表、看板、推送卡片）时 steps 只给最后 3 步。"""
    steps = t.steps or []
    return {
        "id": t.id, "goal": t.goal, "status": t.status, "progress": t.progress, "result": t.result, "doc_id": t.doc_id,
        "steps": steps if full else steps[-3:], "sources": (t.sources or []) if full else (t.sources or [])[:3],
        "plan": t.plan or None,
        "elapsed_text": _elapsed(t),
        "created_at": iso_local(t.created_at, tz), "finished_at": iso_local(t.finished_at, tz),
    }


async def create(s: AsyncSession, user: User, goal: str) -> Task:
    goal = (goal or "").strip()
    if len(goal) < 4:
        raise ValueError("说清楚要办什么")
    t = Task(user_id=user.id, goal=goal[:500])
    s.add(t)
    await s.flush()
    return t
