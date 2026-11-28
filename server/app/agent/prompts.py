from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Habit, Memory, Occurrence, Proposal, Reminder, User
from ..schemas import agent_name_of
from ..services import records
from ..reminders.schedule import repeat_text
from ..timeutil import describe_now, human_time

_PERSONA = (Path(__file__).parent / "persona.md").read_text(encoding="utf-8")

STYLES = {
    "gentle": "你的性格：温柔体贴。多一点关心和鼓励，语气软一些，但不啰嗦、不肉麻。",
    "crisp": "你的性格：干脆利落。像靠谱的助理，能一句话说完就不说两句，不寒暄。",
    "witty": "你的性格：有点损。像认识多年的老朋友，说话带点幽默，催事时可以调侃两句，但不刻薄、不伤人，正事一点不含糊。",
}


CHANNEL_NOTES = {
    "oa": "这次对话发生在服务号里，你的回复会作为一条微信消息发出：控制在 200 字以内，不用 Markdown 标题、表格和加粗。",
    "mp": "这次对话发生在小程序里：可以稍长，可以用简单的列表。",
    "push": "这是你到点主动发给用户的内容，用户此刻没有在和你说话：直接给内容，200 字以内，不用 Markdown 标题和表格。",
}


async def system_prompt(s: AsyncSession, user: User, channel: str) -> str:
    st = get_settings()
    tz = user.timezone
    parts = [_PERSONA.replace("{agent_name}", agent_name_of(user)), STYLES.get(user.agent_style, STYLES["gentle"])]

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
        extra = {"agent": "，到点生成内容", "followup": "，到时你来问", "habit": "，习惯打卡"}.get(r.kind, "")
        if r.kind == "watch":
            extra = f"，在帮用户盯着（上次：{(r.watch_state or '还没查')[:60]}）"
        if r.from_label:
            extra += f"，{r.from_label}帮设的"
        lines.append(f"- [r{r.id}] {r.title} · {rule} · 下次 {human_time(r.next_fire_at, tz)}{extra}")
    parts.append("## 已设好的提醒\n\n" + ("\n".join(lines) or "- （没有）"))

    props = (
        await s.execute(
            select(Proposal).where(Proposal.user_id == user.id, Proposal.status == "pending")
            .order_by(Proposal.id.desc()).limit(3)
        )
    ).scalars().all()
    if props:
        lines = []
        for p in props:
            items = "；".join(f"{i}. {it.get('label', '')}" for i, it in enumerate(p.items or []))
            lines.append(f"- [p{p.id}] {p.summary}：{items}")
        parts.append("## 等用户点头的确认卡片（用户说好/不用时调用 decide_proposal）\n\n" + "\n".join(lines))

    groups = await records.lists_overview(s, user, recent_done_days=0)
    if groups:
        lines = [f"- {g['name']}：{len([i for i in g['items'] if not i['done']])} 项未完成" for g in groups]
        parts.append("## 用户的清单\n\n" + "\n".join(lines))
    habits = (
        await s.execute(select(Habit).where(Habit.user_id == user.id, Habit.archived.is_(False)))
    ).scalars().all()
    if habits:
        lines = []
        for h in habits:
            o = await records.habit_out(s, user, h)
            lines.append(f"- {h.name}：连续 {o['streak']} 天，今天{'已' if o['done_today'] else '还没'}打卡")
        parts.append("## 用户的习惯\n\n" + "\n".join(lines))

    parts.append(
        "## 用户设置\n\n"
        f"- 没确认时每 {user.nag_interval_min} 分钟追问一次，最多 {user.nag_max} 次\n"
        f"- 所在城市：{user.city or '不知道'}\n"
        f"- 主动跟进：{'开' if user.followups_enabled else '关（不要约跟进）'}"
    )
    return "\n\n".join(parts)
