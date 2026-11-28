from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Memory, Occurrence, Reminder, User
from ..reminders.schedule import repeat_text
from ..timeutil import describe_now, human_time

_PERSONA = (Path(__file__).parent / "persona.md").read_text(encoding="utf-8")

CHANNEL_NOTES = {
    "oa": "这次对话发生在服务号里，你的回复会作为一条微信消息发出：控制在 200 字以内，不用 Markdown 标题、表格和加粗。",
    "mp": "这次对话发生在小程序里：可以稍长，可以用简单的列表。",
    "push": "这是你到点主动发给用户的内容，用户此刻没有在和你说话：直接给内容，200 字以内，不用 Markdown 标题和表格。",
}


async def system_prompt(s: AsyncSession, user: User, channel: str) -> str:
    st = get_settings()
    tz = user.timezone
    parts = [_PERSONA.replace("{agent_name}", st.agent_name)]

    parts.append(f"## 现在\n\n- 当前时间：{describe_now(tz)}（用户时区 {tz}）\n- {CHANNEL_NOTES[channel]}")

    memories = (
        await s.execute(
            select(Memory).where(Memory.user_id == user.id).order_by(Memory.updated_at.desc()).limit(st.memory_limit)
        )
    ).scalars().all()
    lines = [f"- [m{m.id}] {m.content}" for m in reversed(memories)] or ["- （还没有）"]
    parts.append("## 你记得的关于用户的事\n\n" + "\n".join(lines))

    pending = (
        await s.execute(
            select(Occurrence, Reminder)
            .join(Reminder, Reminder.id == Occurrence.reminder_id)
            .where(Occurrence.user_id == user.id, Occurrence.status.in_(("sent", "pending")))
            .order_by(Occurrence.scheduled_at.desc())
            .limit(10)
        )
    ).all()
    if pending:
        lines = []
        for o, r in pending:
            state = "还没发出" if o.status == "pending" else f"已发出，追问过 {o.nag_count} 次"
            lines.append(f"- [o{o.id}] {r.title}（{human_time(o.scheduled_at, tz)}，{state}）")
        parts.append("## 等用户确认的提醒\n\n" + "\n".join(lines))

    upcoming = (
        await s.execute(
            select(Reminder)
            .where(Reminder.user_id == user.id, Reminder.status == "active")
            .order_by(Reminder.next_fire_at)
            .limit(15)
        )
    ).scalars().all()
    lines = []
    for r in upcoming:
        rule = repeat_text(r.repeat) or "一次性"
        extra = "，到点生成内容" if r.kind == "agent" else ""
        lines.append(f"- [r{r.id}] {r.title} · {rule} · 下次 {human_time(r.next_fire_at, tz)}{extra}")
    parts.append("## 已设好的提醒\n\n" + ("\n".join(lines) or "- （没有）"))

    parts.append(
        f"## 用户设置\n\n- 没确认时每 {user.nag_interval_min} 分钟追问一次，最多 {user.nag_max} 次"
    )
    return "\n\n".join(parts)
