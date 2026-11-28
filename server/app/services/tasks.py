"""后台任务：排队 → 引擎取出来跑（只读工具、步数上限更高）→ 推送结果卡片。"""

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Task, User
from ..timeutil import iso_local


def task_out(t: Task, tz: str) -> dict:
    return {
        "id": t.id, "goal": t.goal, "status": t.status, "progress": t.progress, "result": t.result, "doc_id": t.doc_id,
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
