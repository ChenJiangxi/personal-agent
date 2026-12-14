"""自动化和「它会做的事」：列表、详情（带最近的运行记录）、开关、改名、删除；工具目录和用量统计。"""

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AutomationRun, ToolCall, User
from ..services import automations as auto, safety
from ..timeutil import utcnow
from .deps import current_user, get_session

router = APIRouter()


async def _own(s, user, aid):
    try:
        return await auto.get_own(s, user, aid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


@router.get("/automations")
async def list_automations(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    rows = await auto.list_for(s, user)
    last = await auto.last_runs(s, [a.id for a in rows])
    return {"items": [auto.automation_out(a, user.timezone, last.get(a.id)) for a in rows], "examples": auto.EXAMPLES}


@router.get("/automations/{aid}")
async def get_automation(aid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    a = await _own(s, user, aid)
    runs = (await s.execute(select(AutomationRun).where(AutomationRun.automation_id == a.id)
                            .order_by(AutomationRun.id.desc()).limit(20))).scalars().all()
    from .. import media

    out_runs = []
    for r in runs:
        o = auto.run_out(r, user.timezone)
        o["actions"] = await media.resign(s, user.id, o["actions"])  # 存的时候没存链接，这里签新的
        out_runs.append(o)
    return {"automation": auto.automation_out(a, user.timezone, runs[0] if runs else None), "runs": out_runs}


class AutomationPatch(BaseModel):
    enabled: bool | None = None
    title: str | None = Field(default=None, max_length=60)


@router.patch("/automations/{aid}")
async def patch_automation(aid: int, body: AutomationPatch, user: User = Depends(current_user),
                           s: AsyncSession = Depends(get_session)):
    a = await _own(s, user, aid)
    await safety.enforce_user_text(user, body.title, scene=2)
    await auto.update_fields(s, user, a, enabled=body.enabled, title=body.title)
    await s.commit()
    last = (await auto.last_runs(s, [a.id])).get(a.id)
    return auto.automation_out(a, user.timezone, last)


@router.delete("/automations/{aid}")
async def delete_automation(aid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    a = await _own(s, user, aid)
    await s.delete(a)
    await s.commit()
    return {"ok": True}


@router.get("/capabilities")
async def capabilities(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from ..agent import llm, registry

    since = utcnow() - timedelta(days=7)
    rows = (await s.execute(
        select(ToolCall.name, func.count(), func.sum(case((ToolCall.ok.is_(True), 1), else_=0)), func.avg(ToolCall.ms))
        .where(ToolCall.user_id == user.id, ToolCall.created_at >= since).group_by(ToolCall.name)
    )).all()
    used = {name: int(n) for name, n, _ok, _ms in rows}
    total = sum(used.values())
    ok_total = sum(int(ok or 0) for _n, _c, ok, _m in rows)
    groups = registry.catalog(used)
    top = sorted(rows, key=lambda r: -int(r[1]))[:5]
    all_tools = [t for g in groups for t in g["tools"]]
    return {
        "groups": groups,
        "stats": {
            "tools": len(all_tools),
            "always": sum(len(g["tools"]) for g in groups if g["always"]),
            "calls_7d": total,
            "ok_rate": round(ok_total * 100 / total) if total else 100,
            "top": [{"name": name, "title": registry.title_of(name), "count": int(n), "avg_ms": int(ms or 0)}
                    for name, n, _ok, ms in top],
            "model": llm.status(),  # 现在走主用还是备用
        },
    }
