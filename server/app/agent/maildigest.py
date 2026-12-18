"""定时邮箱播报：早上按用户设定时间做首次汇总，白天每隔数小时合批查一次新邮件，挑出真正要关注的推送；没有重要新信不打扰。"""

import json
import logging
import re

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..reminders import delivery
from ..services import inbox, mail, usage
from ..timeutil import now_local, utcnow
from . import llm

log = logging.getLogger(__name__)

# 本地跳过纯一次性登录/注册验证码，避免白调一次模型；但保留异地/新设备等安全告警
_OTP_NOISE_RE = re.compile(r"验证码|动态码|verification\s*code|one-time\s*(passcode|password)|\bOTP\b", re.I)
_SECURITY_KEEP_RE = re.compile(r"异常|异地|新设备|未知设备|修改密码|安全提醒|安全告警|风险|封禁|冻结|suspicious|unusual", re.I)

PROMPT = """下面是用户邮箱里新收到的邮件。挑出真正值得用户看一眼或处理的，最多 5 封，没有就输出 []。

必须保留以下类型（即使由系统自动发出也要保留）：
- 面试、笔试、招聘投递回执、初筛/进度更新、offer 或拒信
- 比赛、考试、活动报名提交确认、审核结果、截止提醒
- 账单、还款、扣费、发票、报销、合同
- 会议邀请、日程变动、机票/火车/酒店行程、快递或订单异常
- 账号异常登录、异地/新设备安全告警
- 真人发来的需要回复或知晓的邮件

不要选：纯商品广告促销、营销推销、普通资讯周报/订阅推送、一次性登录验证码、社区点赞关注类通知。
只输出 JSON 数组，每项 {{"n": 编号, "why": "一句话说要做什么或关键信息，24 字以内，带日期/编号/金额"}}。

{emails}
"""


def _is_obvious_noise(m: dict) -> bool:
    subj = str(m.get("subject") or "")
    if not subj:
        return False
    return bool(_OTP_NOISE_RE.search(subj) and not _SECURITY_KEEP_RE.search(subj))


async def run(s: AsyncSession, user: User, *, is_morning: bool = False) -> str:
    acc = await mail.get_account(s, user)
    if acc is None or not acc.digest:
        return "skipped"
    now = utcnow()
    acc.last_checked_at = now  # 先记下检查时间与日期，出错也不在短时间内反复重试
    acc.last_digest_on = now_local(user.timezone).strftime("%Y-%m-%d")
    await s.commit()
    if await usage.over_limit(s, user, 0.8):
        return "over_limit"
    try:
        emails = await mail.digest_new(s, user, limit=20)
    except mail.MailError as e:
        await s.commit()
        log.info("用户 %s 邮箱整理失败：%s", user.id, e)
        return "error"
    emails = [m for m in emails if not _is_obvious_noise(m)]
    if not emails:
        await s.commit()
        return "empty"
    listing = "\n".join(
        f"{i + 1}. 发件人：{m['from']}｜标题：{m['subject']}｜时间：{m.get('date') or ''}｜摘要：{m['snippet']}"
        for i, m in enumerate(emails)
    )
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
    head = f"今天邮箱里要看的 {len(chosen)} 封：\n" if is_morning else f"刚收到 {len(chosen)} 封要关注的邮件：\n"
    text = head + "\n".join(lines)
    mp_title = "今天要看的邮件" if is_morning else "新收到重要邮件"
    channel = await delivery.send_free(
        s, user, delivery.fit_oa(text, delivery.mp_link("在小程序里看", "pages/chat/index")), "pages/chat/index",
        {"title": mp_title, "time": now_local(user.timezone).strftime("%Y年%m月%d日 %H:%M"),
         "note": delivery.mp_snippet(chosen[0]["subject"]) or f"共 {len(chosen)} 封重要邮件"},
        actions=[{"type": "email_digest", "emails": chosen[:5]}], record_always=True,
    )
    if channel is None:
        await inbox.put(s, user, text)
    await s.commit()
    return f"sent:{channel or 'inbox'}"
