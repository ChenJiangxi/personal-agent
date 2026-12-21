import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ConversationSummary, Habit, Occurrence, Proposal, Reminder, User
from ..schemas import agent_name_of
from ..services import family, goals, images, mail, memory, money, people, proposals, records, saved, skills, spaces, stickers
from ..reminders.schedule import repeat_text
from ..timeutil import describe_now, human_time, utcnow
from . import mcp_tools

_PERSONA = (Path(__file__).parent / "persona.md").read_text(encoding="utf-8")

# 用户问「以前」时把已经不成立的旧记忆也带上；问「我说过的那个」却没找到记忆时，提醒模型别编
PAST_CUE = re.compile(r"以前|之前|原来|过去|当初|什么时候(开始|变|换)|还是.*吗")
ASK_MEMORY_CUE = re.compile(r"我(之前|上次|以前|那天)?(说|讲|提|告诉)过|上次(说|讲|提)|你还记得|记不记得|叫什么来着|是哪(家|个|天)来着|我(喜欢|爱|讨厌|不吃)什么")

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


async def system_prompt(
    s: AsyncSession,
    user: User,
    channel: str,
    *,
    query: str = "",
    fired_intents: list | None = None,
    inbox_text: str = "",
    tool_menu: str = "",
    crisis: bool = False,
    recent_done: str = "",
    split: bool = False,
    date_hints: list[str] | None = None,
) -> str | tuple[str, str]:
    """query：用户这句话，用来检索相关记忆；fired_intents：本轮命中的事件约定；inbox_text：你不在时没发出去的。

    顺序有讲究：前半段（人设、性格、渠道、画像、技能、设置）很少变，连续几轮完全相同，
    模型服务商的前缀缓存能命中；后半段（时间、检索结果、待办状态）每轮都变，放在最后。
    """
    tz = user.timezone
    # ---------- 稳定的前半段 ----------
    parts = [
        _PERSONA.replace("{agent_name}", agent_name_of(user)).replace("{user_title_rule}", _title_rule(user)),
        STYLES.get(user.agent_style, STYLES["gentle"]),
        f"## 渠道\n\n{CHANNEL_NOTES[channel]}",
    ]
    profile = await memory.get_profile(s, user)
    parts.append("## 你对用户的了解（画像）\n\n" + memory.render_profile(profile))
    pins = await memory.pinned(s, user)
    if pins:
        parts.append("## 一直要记着的（推荐吃的、安排活动、买东西之前先想到）\n\n" + "\n".join(f"- {m.content}" for m in pins))
    catalog = await skills.render_for_prompt(s, user)
    if catalog:
        parts.append("## 技能（做对应的事之前先用 skill_view 看做法）\n\n" + catalog)
    sp_lines = await spaces.render_for_prompt(s, user)
    if sp_lines:
        parts.append("## 专属页面（改之前先 space_read 看结构）\n\n" + sp_lines)
    ext = mcp_tools.prompt_note()
    if ext:
        parts.append("## 外部服务（工具名以 mcp_ 开头）\n\n" + ext)
    acc = await mail.get_account(s, user)
    fam = await family.prompt_note(s, user)
    parts.append(
        "## 用户设置\n\n"
        f"- 怎么称呼用户：{user.user_title or '不加称呼'}\n"
        f"- 用户时区：{tz}\n"
        f"- 没确认时每 {user.nag_interval_min} 分钟追问一次，最多 {user.nag_max} 次\n"
        f"- 所在城市：{user.city or '不知道'}\n"
        f"- 主动跟进：{'开' if user.followups_enabled else '关（不要约跟进）'}\n"
        f"- 邮箱：{('已连 ' + acc.address + ('（可以找信读信，也能在用户点头后发信）' if acc.can_send else '（只读：能找信读信，不能发；要发信请他在邮箱页打开「允许替我发信」）')) if acc else '没连（用户想让你看邮件，就请他在小程序「我的 → 邮箱」里连上）'}\n"
        f"- 记事柴表情包：{'系统内置 24 张折耳柴表情包，用户要表情包、打招呼、道谢或办完事时会自动跟在你的文字后发出；用户要表情包时直接简短配合回应即可，不要说发不了表情包，也不要说成「做图没开通」' if stickers.enabled() else '暂未启用'}\n"
        f"- 做图（自定义画海报/贺卡/插画，不含内置表情包）：{'可以用 create_image' if images.available() else '暂未提供，用户要自定义画图就直说'}\n"
        f"- 算一算（run_python）：{await _code_note()}\n"
        f"- 微信运动：{('已接上，每天目标 ' + str(user.step_goal) + ' 步' if user.step_goal else '已接上') if user.werun else '没接（想看步数请他在「我的 → 更多偏好设置」里打开同步微信运动）'}\n"
        f"- 早报：{('每天 ' + (user.briefing_time or '07:30') + '，会按组列出当天要做的清单项') if user.briefing_enabled else '关了'}\n"
        f"- 晚间小结：{('每晚 ' + (user.reflection_time or '21:30') + ' 发今天的小结（做完几件、还剩什么、接下来几天、要不要挪），最后问一句今天怎么样') if user.reflection_enabled else '关了'}\n"
        f"- 家庭：{fam or '还没有（想和家人共享清单，请他在小程序「功能 → 家庭」里建一个，把家人拉进来）'}"
    )

    # 更早对话的摘要只在压缩时变：放在稳定的这一段末尾，紧挨着历史
    summary = await s.get(ConversationSummary, user.id)
    if summary and summary.summary:
        parts.append("## 更早对话的摘要\n\n" + summary.summary)
    stable_n = len(parts)

    # ---------- 每轮会变的后半段 ----------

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
        if r.lead_min:
            extra += f"，提前 {r.lead_min} 分钟先叫一次"
        lines.append(f"- [r{r.id}] {r.title} · {rule} · 下次 {human_time(r.next_fire_at, tz)}{extra}")
    parts.append("## 已设好的提醒\n\n" + ("\n".join(lines) or "- （没有）"))

    props = (
        await s.execute(
            select(Proposal).where(
                Proposal.user_id == user.id,
                Proposal.status == "pending",
                Proposal.created_at >= utcnow() - proposals.EXPIRE_AFTER,
            ).order_by(Proposal.id.desc()).limit(3)
        )
    ).scalars().all()
    if props:
        lines = []
        for p in props:
            items = "；".join(f"{i}. {it.get('label', '')}" for i, it in enumerate(p.items or []))
            lines.append(f"- [p{p.id}] {p.summary}：{items}")
        parts.append("## 等用户点头的确认卡片（用户说好/不用时调用 decide_proposal）\n\n" + "\n".join(lines))

    goal_lines = await goals.render_for_prompt(s, user)
    if goal_lines:
        parts.append("## 用户的目标（用户说做完了哪步，用 update_goal 勾掉）\n\n" + goal_lines)

    open_lists = await records.render_open_lists(s, user, limit=30)
    if open_lists:
        parts.append("## 用户的未完成清单（新增前先核对，同一件事用 update_list_item / set_list_items_due 更新，不要重复新建；发现重复用 merge_list_items 合并）\n\n" + open_lists)
    todo = records.render_todo(await records.todo_day(s, user), with_ids=True)
    if todo:
        parts.append("## 今天要做的（清单里排在今天的，按用户的分组；做完了用 check_list_items 勾掉）\n\n" + todo)
    habits = (
        await s.execute(select(Habit).where(Habit.user_id == user.id, Habit.archived.is_(False)))
    ).scalars().all()
    if habits:
        lines = []
        for h in habits:
            o = await records.habit_out(s, user, h)
            lines.append(f"- {h.name}：连续 {o['streak']} 天，今天{'已' if o['done_today'] else '还没'}打卡")
        parts.append("## 用户的习惯\n\n" + "\n".join(lines))

    due_bills = [b for b in await money.bills(s, user) if money.bill_out(b, user)["days_left"] <= 3]
    if due_bills:
        parts.append("## 快到期的固定支出\n\n" + "\n".join(
            f"- {o['name']} {o['amount']:g} 元，{o['next_due_text']}" + ("（自动续费）" if o["auto_renew"] else "")
            for o in (money.bill_out(b, user) for b in due_bills[:5])))

    soon = await people.upcoming(s, user, within_days=14, limit=3)
    if soon:
        lines = [f"- {p.name}的{o['label']}：{o['next_text']}，还有 {o['days_left']} 天" + (f"（{o['date_text']}）" if o["lunar"] else "")
                 for p, o in soon]
        parts.append("## 最近的日子\n\n" + "\n".join(lines))

    if query:
        hits = await memory.search(s, user, query, k=5)
        if hits:
            parts.append("## 和这句话相关的记忆\n\n" + memory.render_hits(hits, tz))
        if PAST_CUE.search(query):
            olds = await memory.search(s, user, query, k=3, past=True)
            if olds:
                parts.append("## 以前成立、现在已经不成立的（用户问以前怎样、什么时候变的）\n\n" + memory.render_hits(olds, tz))
        if not hits and ASK_MEMORY_CUE.search(query):
            parts.append("## 和这句话相关的记忆\n\n（没找到。用户在问以前说过的事：先用 recall 再翻一遍；还是没有就直说不记得了，"
                         "请他再说一次，不要编。）")
        who = await people.mentioned(s, user, query)
        if who:
            parts.append("## 这句话里提到的人（关于 TA 的新信息用 person_save 记下）\n\n"
                         + "\n".join(people.render_person(p, tz) for p in who))
        # 只在像是问收藏的时候找，免得每句话都多读一遍收藏；其它时候模型需要会自己调 search_saved
        found = await saved.search(s, user, query, k=3) if saved.CUE.search(query) else []
        if found:
            parts.append("## 收藏里可能相关的（要细节先 read_saved）\n\n" + saved.render_hits(found))
    if fired_intents:
        lines = [f"- 用户说到了「{'、'.join(i.triggers)}」→ {i.note}" for i in fired_intents]
        parts.append("## 触发的约定（自然地提一句）\n\n" + "\n".join(lines))
    if inbox_text:
        parts.append("## 你不在时没能发出去的消息（先简短带一句，再回应用户这句话）\n\n" + inbox_text)

    from ..services import journal

    if channel != "push" and await journal.asked_tonight(s, user):
        parts.append("## 今晚的复盘\n\n你今晚问过用户今天过得怎么样，还没记日记。用户接下来说的今天的事、心情，"
                     "用 journal_save 记进今天的日记（看得出心情就填 mood），再简短回应一两句，别追问太多。")
    if tool_menu:
        parts.append("## 还没拿出来的能力\n\n" + tool_menu)
    if recent_done:
        parts.append("## 这段对话里已经办成的事（以这里为准；用户说「刚才那个」「改成……」时用这些编号。"
                     "只有调用工具才算办，回答里不要写这种清单）\n\n" + recent_done)
    parts.append(f"## 现在\n\n当前时间：{describe_now(tz)}" + (
        "\n\n用户这句话里的日期（已经算好，直接用）：\n" + "\n".join(f"- {x}" for x in date_hints) if date_hints else ""))
    if crisis:
        from . import crisis as crisis_mod

        parts.append(crisis_mod.NOTE)  # 放在最后，离用户这句话最近
    if split:
        return "\n\n".join(parts[:stable_n]), "\n\n".join(parts[stable_n:])
    return "\n\n".join(parts)


def _title_rule(user: User) -> str:
    if user.user_title:
        return (f"- 用户希望你叫他「{user.user_title}」。像熟人助理一样在回复里自然带一声「{user.user_title}」"
                f"（如「{user.user_title}，记好了」「{user.user_title}，明天有两件事…」），"
                "新一天的对话、打招呼、催事、办完事或每 2–3 轮对话用一次，一轮最多一次，不要每句都堆。"
                "他说想换个叫法，用 update_settings 改 user_title。")
    return "- 用户没说过想被怎么称呼，就不加称呼。他说了（「叫我老大」「叫我小王就行」），用 update_settings 存进 user_title。"


async def _code_note() -> str:
    from . import sandbox

    ok, note = sandbox.available()
    if not ok:
        return f"没开通（{note}），要精确计算就一步步列式子"
    libs = await sandbox.libraries()
    return "能用，" + ("可用的库：" + "、".join(libs) if libs else "只有 Python 标准库（没有 pandas、matplotlib）") + \
        "；要精确计算、处理表格、画图时用它"
