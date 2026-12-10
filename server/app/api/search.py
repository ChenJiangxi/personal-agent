"""「功能」页的搜索框：一个词同时找提醒、清单、记忆、收藏、文档、日记、身边的人、发来过的文件、聊天记录。

后面几样用的是聊天里「回想」那一套（services/recall），提醒和清单不在里面，这里按字面另找。
不翻邮件：要连邮箱服务器，慢，搜索框里等不起；想找邮件在聊天里问。
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ListItem, Reminder, User
from ..reminders.schedule import repeat_text
from ..services import recall as recall_svc
from ..timeutil import human_time
from .deps import current_user, get_session

router = APIRouter()

ORDER = ["reminders", "lists", "memory", "people", "saved", "docs", "journal", "files", "chat"]
LABELS = {"reminders": "提醒", "lists": "清单", **recall_svc.LABELS}
PER_GROUP = 5


@router.get("/search")
async def search(q: str = Query(min_length=1, max_length=60), user: User = Depends(current_user),
                 s: AsyncSession = Depends(get_session)):
    q = q.strip()
    found: dict[str, list[dict]] = {k: [] for k in ORDER}
    rems = (await s.execute(
        select(Reminder).where(Reminder.user_id == user.id, Reminder.status == "active", Reminder.title.contains(q))
        .order_by(Reminder.next_fire_at).limit(PER_GROUP)
    )).scalars().all()
    for r in rems:
        found["reminders"].append({
            "title": r.title, "when": human_time(r.next_fire_at, user.timezone) if r.next_fire_at else "",
            "snippet": repeat_text(r.repeat) or "一次性", "ref": {"reminder_id": r.id, "kind": r.kind}})
    items = (await s.execute(
        select(ListItem).where(ListItem.user_id == user.id, ListItem.content.contains(q))
        .order_by(ListItem.done, ListItem.id.desc()).limit(PER_GROUP)
    )).scalars().all()
    for it in items:
        found["lists"].append({"title": it.content, "when": "", "snippet": it.list_name + ("（已完成）" if it.done else ""),
                               "ref": {"list_name": it.list_name, "item_id": it.id}})
    sources = [x for x in recall_svc.SOURCES if x != "email"]
    for h in await recall_svc.recall(s, user, q, sources, k=24):
        group = found.get(h["source"])
        if group is not None and len(group) < PER_GROUP:
            group.append({"title": h["title"], "when": h["when"], "snippet": h["snippet"], "ref": h["ref"]})
    return {"query": q, "groups": [{"source": k, "label": LABELS.get(k, k), "items": found[k]} for k in ORDER if found[k]]}
