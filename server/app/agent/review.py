"""后台回顾和对话压缩。由 jobs.py 在用户聊完一阵后调用，不占用户等待时间。

回顾：看上次回顾之后的对话，用记忆工具把值得记的写进画像或记忆条目，发现重复的流程就存成技能。
压缩：当前这一段之前的消息合成一份摘要，提示里只带摘要 + 近期原文。
"""

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ConversationSummary, Memory, Message, User
from ..services import memory, skills
from ..timeutil import WEEKDAY_CN, describe_now, to_local, utcnow
from . import llm, tools
from .runner import _loop

log = logging.getLogger(__name__)

REVIEW_SYSTEM = """你在后台帮一个私人助理整理它对用户的记忆。用户看不到你，你不用回复任何人，只用工具。
现在是 {now}。对话里每句话前面标了说这句话的日期和星期，「明天」「下周三」按那句话的日期换算。

规则（照做）：
1. 只记这段对话里能指出来源的事。不要推断性格、情绪倾向或「用户是个怎样的人」。
2. 一次性的请求不是长期偏好：「这次帮我订靠窗」不等于「一直喜欢靠窗」，除非用户说了「以后都」。
2.1 用户随口问的、假设的情况（「如果我明年……」「只是问问」）不记；助理提的建议，用户没接受的，不记成用户的打算。
2.2 说到轻生、自伤的话不记（当时已经处理过，记下来会每轮都带着）。
2.3 助理嘴上说「改好了」「设好了」不算数：只有后面标了「（这一轮办了：…）」的才真办了，以那里写的为准；没标的，不要把助理说的时间、内容记成事实。
3. 天天用得上、长期不变的（住哪、工作、作息、明确说过的做事偏好，以及过敏、忌口、慢性病、在吃的药这类健康和安全的限制）→ profile_update；关于某个具体的人（家人朋友同事的生日、喜好、忌口、近况）→ person_save；其它 → memory_add，写成带时间和人名的完整句子。
4. 和已有内容重复的不再记。记忆条目变了（换了口味、搬了家、换了工作）就 memory_add 记新的，since 填开始的日期，旧的会自动标成「不再成立」，不要 memory_forget；画像里的行变了用 replace 改那一行。
4.1 说到时间一律写成具体日期：按那句话前面标的时间换算（那天说「下周三」就写成那个周三的日期），不要写「明天」「下周」。
5. 同样的多步流程在对话里出现了第二次（或用户说「以后都这样」），用 skill_save 存成技能，步骤写清用哪些工具。
6. 用户说过「别记」「忘掉」的，照做。
7. 没什么值得记的就什么都不做，直接结束。

### 当前画像
{profile}

### 已有记忆（最近 40 条）
{memories}

### 已有技能
{skills}
"""

SUMMARY_PROMPT = """把下面这段较早的对话压缩成摘要，给助理以后接着聊用。只写确实发生过的，按这个格式，每项 1–5 条，没有就写「无」：

目标：用户这段时间想办成的事
约束和偏好：用户提过的限制、喜好
已经办完：
正在办：
还欠用户的回复：用户问了但还没答、答应了还没做的
下一步：

要求：
- 总字数控制在 2000 字以内，优先保留仍在进行的事项、约束偏好与还欠用户的回复，避免超长被截断。
- 人名和称呼、日期、金额、地点、用户纠正过的说法（写成「原来说 A，后来改成 B」）、你答应过的事和设过的提醒，照原样写，不要概括掉。
- 对话里每句话前面标了日期，「明天」「下周三」换成具体日期再写。
- 只写对话里真有的；助理说的建议，用户没接受的，不要写成用户的打算。

已有摘要（合并进去，不要丢掉仍然有效的内容；早已办完、和现在无关的可以删掉）：
{old}

对话：
{transcript}
"""


def _stamp(dt, tz: str) -> str:
    """完整的日期、星期和时间：只写「今天 23:41」的话，模型换算不出「下周三」是哪天。"""
    loc = to_local(dt, tz)
    return f"{loc:%Y-%m-%d} 周{WEEKDAY_CN[loc.weekday()]} {loc:%H:%M}"


def _transcript(rows: list[Message], tz: str, cap: int = 500) -> str:
    out = []
    for m in rows:
        who = "用户" if m.role == "user" else ("助理（主动发出）" if m.channel == "push" else "助理")
        text = m.text if len(m.text) <= cap else m.text[:cap] + "…"
        if m.role == "assistant" and m.actions:
            from .runner import _did

            text += _did(m.actions)  # 实际办成了什么：助理嘴上说改好了、其实没调工具的，这里没有
        out.append(f"[{_stamp(m.created_at, tz)}] {who}：{text}")
    return "\n".join(out)


async def review(s: AsyncSession, user: User) -> None:
    rows = (
        await s.execute(
            select(Message).where(Message.user_id == user.id, Message.id > user.last_review_msg_id)
            .order_by(Message.id).limit(60)
        )
    ).scalars().all()
    if not rows:
        return
    profile = await memory.get_profile(s, user)
    mems = (
        await s.execute(
            select(Memory).where(Memory.user_id == user.id, Memory.status == "active")
            .order_by(Memory.observed_at.desc()).limit(40)
        )
    ).scalars().all()
    system = REVIEW_SYSTEM.format(
        now=describe_now(user.timezone),
        profile=memory.render_profile(profile),
        memories="\n".join(f"- [m{m.id}] （{m.kind}）{m.content}" for m in mems) or "（无）",
        skills=await skills.render_for_prompt(s, user) or "（无）",
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "这段对话：\n" + _transcript(rows, user.timezone)},
    ]
    src_token = memory.current_source.set({"source": "review", "text": ""})  # 回顾里记的：原话由 memory_add 的 quote 给
    try:
        await _loop(s, user, messages, tools.REVIEW_TOOLS, None, None, max_steps=8, model=llm.cheap_model())
        await s.refresh(user)
        user.last_review_msg_id = rows[-1].id
        user.last_review_at = utcnow()
        await s.commit()
    finally:
        memory.current_source.reset(src_token)
    await compact(s, user)


async def compact(s: AsyncSession, user: User) -> None:
    """把「当前这一段」之前、还没进摘要的消息压进摘要。"""
    from .runner import SESSION_GAP

    summary = await s.get(ConversationSummary, user.id)
    covered = summary.covered_until_id if summary else 0
    rows = (
        await s.execute(
            select(Message).where(Message.user_id == user.id, Message.id > covered)
            .order_by(Message.id).limit(120)
        )
    ).scalars().all()
    if len(rows) < 30:
        return
    # 留最后 12 条和当前这一段不压
    cut = len(rows) - 12
    for i in range(len(rows) - 1, 0, -1):
        if rows[i].created_at - rows[i - 1].created_at > SESSION_GAP:
            cut = min(cut, i)
            break
    old_part = rows[:cut]
    if len(old_part) < 10:
        return
    text = await llm.complete(
        [{"role": "user", "content": SUMMARY_PROMPT.format(old=(summary.summary if summary else "") or "无",
                                                            transcript=_transcript(old_part, user.timezone, 300))}],
        model=llm.cheap_model(),
    )
    from ..services import usage

    await usage.add(s, user, 1)
    if not text:
        return
    if summary is None:
        summary = ConversationSummary(user_id=user.id)
        s.add(summary)
    summary.summary = text[:3000]
    summary.covered_until_id = old_part[-1].id
    await s.commit()
    log.info("用户 %s 的对话压缩到消息 %s", user.id, summary.covered_until_id)
