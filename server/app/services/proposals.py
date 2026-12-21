"""先问再做：模型把想办的事写成一张确认卡片，用户点头后逐项执行。"""

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Proposal, User
from ..timeutil import iso_local, utcnow

EXPIRE_AFTER = timedelta(days=3)


def current_status(p: Proposal) -> str:
    if p.status == "pending" and p.created_at < utcnow() - EXPIRE_AFTER:
        return "expired"
    return p.status


def proposal_out(p: Proposal, tz: str) -> dict:
    return {
        "id": p.id,
        "summary": p.summary,
        "items": [{"index": i, "label": it.get("label", "")} for i, it in enumerate(p.items or [])],
        "status": current_status(p),
        "results": p.results or [],
        "decided_at": iso_local(p.decided_at, tz),
    }


async def decide(s: AsyncSession, user: User, p: Proposal, approve: bool, indexes: list[int] | None = None):
    """返回执行产生的 action 列表。执行走 tools.execute(confirmed=True)，同样会记进「做过的事」。"""
    import json

    from ..agent import tools

    status = current_status(p)
    if status != "pending":
        raise ValueError({"approved": "已经办过了", "rejected": "已经说过不用了", "expired": "这张卡片过期了"}.get(status, "不能再操作"))
    if not approve:
        p.status, p.decided_at = "rejected", utcnow()
        await s.flush()
        return []
    items = list(p.items or [])
    if indexes is None:
        chosen = set(range(len(items)))
    else:
        try:
            chosen = {int(i) for i in indexes if 0 <= int(i) < len(items)}
        except (TypeError, ValueError) as e:
            raise ValueError("indexes 必须是整数列表") from e
        if not chosen:
            raise ValueError("没有选到有效的项目")
    results, actions = [], []
    for i, it in enumerate(items):
        if i not in chosen:
            continue  # 没选的不是失败；前端按缺失结果显示「没选，没办」
        result, action = await tools.execute(s, user, it["tool"], json.dumps(it.get("args") or {}, ensure_ascii=False),
                                             confirmed=True)
        if result.get("ok"):
            results.append({"index": i, "ok": True, "label": it.get("label", "已办")})
        else:
            results.append({"index": i, "ok": False, "label": f"没办成：{result.get('error', '')}"})
        if action:
            actions.append(action)
    # 某一项失败时 execute 会回滚并让会话里的对象过期，重新加载后再写结果
    await s.refresh(p)
    p.status, p.results, p.decided_at = "approved", results, utcnow()
    await s.commit()
    return actions
