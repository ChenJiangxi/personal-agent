"""每天早上整理邮箱：挑出真正要处理的几封（账单、会议、要回复的），推一条消息。没有就不打扰。"""

import json
import logging
import re

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..reminders import delivery
from ..services import inbox, mail, usage
from ..timeutil import now_local
from . import llm

log = logging.getLogger(__name__)

PROMPT = """下面是用户邮箱里最近一天的未读邮件。挑出今天真正需要用户看一眼或处理的（账单和还款、要回复的人、会议和日程、快递和订单异常、截止日期、重要通知），
广告、订阅号、营销、系统通知、群发不要选。最多 5 封，没有就输出 []。
只输出 JSON 数组，每项 {{"n": 编号, "why": "一句话说要做什么或关键信息，20 字以内，带日期和金额"}}。

{emails}
"""


async def run(s: AsyncSession, user: User) -> str:
    acc = await mail.get_account(s, user)
    if acc is None or not acc.digest:
        return "skipped"
    acc.last_digest_on = now_local(user.timezone).strftime("%Y-%m-%d")  # 先记下，出错也不在今天反复重试
    await s.commit()
    if await usage.over_limit(s, user, 0.8):
        return "over_limit"
    try:
        emails = await mail.unread_new(s, user, limit=20)
    except mail.MailError as e:
        await s.commit()
        log.info("用户 %s 邮箱整理失败：%s", user.id, e)
        return "error"
    if not emails:
        await s.commit()
        return "empty"
    listing = "\n".join(f"{i + 1}. 发件人：{m['from']}｜标题：{m['subject']}｜摘要：{m['snippet']}" for i, m in enumerate(emails))
    raw = await llm.complete([{"role": "user", "content": PROMPT.format(emails=listing)}], model=llm.cheap_model())
    await usage.add(s, user, 1)
    m = re.search(r"\[.*\]", raw or "", re.S)
    try:
        picks = json.loads(m.group(0)) if m else []
    except ValueError:
        picks = []
    chosen = []
    for p in picks if isinstance(picks, list) else []:
        try:
            n = int(p.get("n"))
        except (TypeError, ValueError, AttributeError):
            continue
        if 1 <= n <= len(emails) and all(c["uid"] != emails[n - 1]["uid"] for c in chosen):
            chosen.append({**emails[n - 1], "why": str(p.get("why") or "")[:40]})
    if not chosen:
        await s.commit()
        return "nothing"
    lines = [f"{i + 1}. {c['from']}：{c['subject'][:30]}" + (f"——{c['why']}" if c["why"] else "") for i, c in enumerate(chosen[:5])]
    text = f"今天邮箱里要看的 {len(chosen)} 封：\n" + "\n".join(lines)
    channel = await delivery.send_free(
        s, user, delivery.fit_oa(text, delivery.mp_link("在小程序里看", "pages/chat/index")), "pages/chat/index",
        {"title": "今天要看的邮件", "time": now_local(user.timezone).strftime("%Y年%m月%d日 %H:%M"),
         "note": delivery.mp_snippet(chosen[0]["subject"]) or f"共 {len(chosen)} 封重要邮件"},
        actions=[{"type": "email_digest", "emails": chosen[:5]}], record_always=True,
    )
    if channel is None:
        await inbox.put(s, user, text)
    await s.commit()
    return f"sent:{channel or 'inbox'}"
