"""目标卡住时自己往前推一步（会员功能：要查资料、多调几次模型）。

什么时候：主动检查发现目标很久没进展或步骤逾期（goals.stale）时，会员走这里，不再只问一句「进展到哪了」；
用户也可以在目标页点「卡住了？」当场要一次。
怎么做：看清卡在哪，需要的话搜资料、读网页、翻记忆和收藏，然后：
- 一张确认卡片（propose_actions）：把卡住的那一步拆成今天、明天就能做完的小步骤，和/或给第一小步设提醒；
- 一条像朋友发的消息：卡在哪、查到了什么有用的、建议先做哪一小步。
只给只读工具和 propose_actions：不直接改数据，用户点头才办。
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Goal, Message, User
from ..timeutil import utcnow
from . import prompts, tools
from .runner import AgentResult, _loop

log = logging.getLogger(__name__)

PROMPT = """（后台任务，用户此刻不在线）目标「{title}」卡住了：{stuck}。
{detail}
请帮他往前推一步：
1. 先想清楚卡在哪：是那一步太大、不知道怎么开始、缺资料，还是时间不够。
2. 需要的话用 web_search、read_webpage 查具体办法（模板、范例、报名要求、常见做法），也可以翻记忆和收藏，用上你知道的他的情况。
3. 用 propose_actions 放一张确认卡片，1 到 3 项：把卡住的那一步拆成两三个今天或明天就能做完的小步骤（update_goal 的 add_steps，带日期，原来那一步不用删）；
   和/或给第一小步设一个提醒（create_reminder，挑他通常有空的时间）。不要直接改数据。
4. 最后只输出给用户的一条消息，120 字以内，像朋友发微信：卡在哪、查到了什么有用的（说出处）、建议先做哪一小步。不说教，不用 Markdown。"""


async def _detail(s: AsyncSession, user: User, goal: Goal) -> str:
    from ..services import goals

    steps = await goals.steps_of(s, goal.id)
    lines = [f"目标编号：[g{goal.id}]（goal_id={goal.id}）"]
    if goal.why:
        lines.append(f"为什么要做：{goal.why}")
    if goal.target_date:
        lines.append(f"目标日期：{goals.day_text(goal.target_date)}")
    if steps:
        lines.append("步骤：")
        for st in steps:
            due = f"（{goals.day_text(st.due)}到期）" if st.due else ""
            lines.append(f"- [s{st.id}] {'✓ ' if st.done else ''}{st.title}{due}")
    if goal.note:
        lines.append(f"最近进展：{goal.note}")
    return "\n".join(lines)


async def run(s: AsyncSession, user: User, goal: Goal, stuck: str) -> AgentResult:
    from .. import tracing

    task = PROMPT.format(title=goal.title, stuck=stuck, detail=await _detail(s, user, goal))
    messages = [
        {"role": "system", "content": await prompts.system_prompt(s, user, "push", query=goal.title)},
        {"role": "user", "content": task},
    ]
    toolset = tools.readonly_tools() + [t for t in tools.TOOLS if t["function"]["name"] == "propose_actions"]
    async with tracing.trace("unstick", user.id, goal.title[:60]):
        return await _loop(s, user, messages, toolset, None, None, max_steps=8)


def _oa_text(text: str, actions: list[dict]) -> str:
    from ..reminders import delivery

    out = text
    for a in actions:
        if a.get("type") == "proposal_created":
            items = a["proposal"]["items"]
            out += "\n\n" + "\n".join(f"{i + 1}. {it['label']}" for i, it in enumerate(items))
            out += "\n回「好」就都办，回「不用」就算了，也可以说只办第几项。"
    return delivery.fit_oa(out, delivery.mp_link("在小程序里看", "pages/chat/index"))


async def deliver(s: AsyncSession, user: User, goal: Goal, result: AgentResult) -> str:
    """发出去：服务号窗口里还剩 2 条以上就发服务号（留位置给提醒），否则只放进聊天记录，下次打开小程序能看到。
    不用订阅消息额度，那是留给提醒的。返回 oa / chat / empty。"""
    from ..reminders import delivery

    text = (result.text or "").strip()
    if not text:
        return "empty"
    from ..services import safety

    ok, _reason = await safety.check_ai_output(user, text, scene=2)
    if not ok:
        return "empty"
    actions = [a for a in result.actions if a.get("type") == "proposal_created"]
    s.add(Message(user_id=user.id, role="assistant", text=text, channel="push", actions=actions or None))
    channel = "chat"
    if await delivery.oa_allowed(s, user, "extra") and await delivery.send_oa(s, user, delivery.keep_alive_note(user, _oa_text(text, actions))):
        channel = "oa"
    goal.last_checkin_at = utcnow()
    await s.commit()
    return channel


async def run_and_deliver(user_id: int, goal_id: int, stuck: str) -> None:
    """目标页点「卡住了？」时在后台跑；同一个人同时只跑一个。"""
    from .. import db
    from ..locks import user_lock

    async with user_lock(user_id), db.session() as s:
        user = await s.get(User, user_id)
        goal = await s.get(Goal, goal_id)
        if user is None or goal is None or goal.user_id != user_id or goal.status != "active":
            return
        title = goal.title  # 回滚后对象会过期，出错时要用的先存下
        try:
            result = await run(s, user, goal, stuck)
            await deliver(s, user, goal, result)
        except Exception:  # noqa: BLE001
            log.exception("目标推进失败 goal=%s", goal_id)
            await s.rollback()
            s.add(Message(user_id=user_id, role="assistant", channel="push",
                          text=f"「{title}」的下一步这次没想出来，过会儿再点一次试试。"))
            await s.commit()
