"""定时邮箱播报：早上按用户设定时间做首次汇总，白天每隔数小时合批查一次新邮件，挑出真正要关注的推送并可一键联动待办/提醒/记账；没有重要新信不打扰。"""

from datetime import date, datetime
import json
import logging
import re

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Proposal, User
from ..reminders import delivery
from ..services import inbox, mail, money, proposals, records, usage
from ..timeutil import now_local, parse_local, utcnow
from . import llm, tools

log = logging.getLogger(__name__)

# 本地跳过纯一次性登录/注册验证码，避免白调一次模型；但保留异地/新设备等安全告警
_OTP_NOISE_RE = re.compile(r"验证码|动态码|verification\s*code|one-time\s*(passcode|password)|\bOTP\b", re.I)
_SECURITY_KEEP_RE = re.compile(r"异常|异地|新设备|未知设备|修改密码|安全提醒|安全告警|风险|封禁|冻结|suspicious|unusual", re.I)

MAX_ACTIONS = 4
ALLOWED_ACTION_TOOLS = {"create_reminder", "add_list_items", "add_expense", "bill_save"}

PROMPT = """当前用户本地时间：{now_str}。
下面是用户邮箱里新收到的邮件。挑出真正值得用户看一眼或处理的（最多 5 封），并在邮件包含**明确日期/时间/金额**时提取可一键代办的建议动作（最多 4 项）。

必须保留以下邮件类型（即使由系统自动发出也要保留）：
- 面试、笔试、招聘投递回执、初筛/进度更新、offer 或拒信
- 比赛、考试、活动报名提交确认、审核结果、截止提醒
- 账单、还款、扣费、发票、报销、合同
- 会议邀请、日程变动、机票/火车/酒店行程、快递或订单异常
- 账号异常登录、异地/新设备安全告警
- 真人发来的需要回复或知晓的邮件

不要选：纯商品广告促销、营销推销、普通资讯周报/订阅推送、一次性登录验证码、社区点赞关注类通知、面试或服务满意度问卷/自愿调研反馈。

只输出一个 JSON 对象，不要别的文字：
{{
  "emails": [{{"n": 编号, "why": "一句话说要做什么或关键信息，24 字以内，带日期/编号/金额"}}],
  "actions": [
    {{"tool": "create_reminder", "label": "设提醒：12月20日 09:00 某事", "args": {{"title": "某事", "at": "YYYY-MM-DD HH:MM", "note": "可选"}}}},
    {{"tool": "add_list_items", "label": "记待办：某事（12月20日）", "args": {{"list": "待办", "items": ["某事"], "due": "YYYY-MM-DD"}}}},
    {{"tool": "add_expense", "label": "记一笔：某项 128 元", "args": {{"amount": 128, "category": "其他", "note": "某项"}}}},
    {{"tool": "bill_save", "label": "记账单：中行信用卡 12月25日 1280元", "args": {{"name": "中行信用卡", "amount": 1280, "cycle": "monthly", "next_due": "YYYY-MM-DD", "remind_days_before": 1}}}}
  ]
}}

动作提取规则：
- 只在邮件里给出了明确具体事项（截止日期、面试/会议时间、明确账单金额与还款日等）时才生成 actions；只是普通进度通知或没给具体金额/时间的，actions 留 []，绝不编造数字或时间。
- create_reminder 的 at 必须晚于当前时间，title 和 note 禁止写「今天/今晚/明天/后天」等相对日期词（写纯事项名和具体月日如「12月20日 20:00 截止」）；add_list_items 不要用「今天/这几天」当 list 名。
- 没有重要邮件时输出 {{"emails": [], "actions": []}}。

{emails}
"""


def _is_obvious_noise(m: dict) -> bool:
    subj = str(m.get("subject") or "")
    if not subj:
        return False
    return bool(_OTP_NOISE_RE.search(subj) and not _SECURITY_KEEP_RE.search(subj))


def _parse_response(raw: str) -> tuple[list, list, bool]:
    text = (raw or "").strip()
    dec = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch not in "{[":
            continue
        try:
            obj, _ = dec.raw_decode(text, idx)
        except ValueError:
            continue
        if isinstance(obj, dict):
            emails = obj.get("emails")
            actions = obj.get("actions")
            return (
                emails if isinstance(emails, list) else [],
                actions if isinstance(actions, list) else [],
                True,
            )
        if isinstance(obj, list):
            return obj, [], True
    return [], [], False


def _sanitize_actions(raw_actions: list, user: User) -> list[dict]:
    """严格校验模型从邮件中提取的联动动作，防止非法参数、过期时间或非白名单工具入库。"""
    if not isinstance(raw_actions, list):
        return []
    now_l = now_local(user.timezone).replace(tzinfo=None)
    out: list[dict] = []
    seen_labels: set[str] = set()
    for a in raw_actions:
        if len(out) >= MAX_ACTIONS or not isinstance(a, dict):
            continue
        tool = str(a.get("tool") or "").strip()
        args = a.get("args")
        label = str(a.get("label") or "").strip()[:80]
        if tool not in ALLOWED_ACTION_TOOLS or not isinstance(args, dict) or not label:
            continue
        clean_args: dict | None = None
        if tool == "create_reminder":
            title = str(args.get("title") or "").strip()[:100]
            at_s = str(args.get("at") or "").strip()
            if not title or not at_s:
                continue
            try:
                dt = parse_local(at_s)
            except ValueError:
                continue
            if dt <= now_l:
                continue
            note = str(args.get("note") or "").strip()[:200]
            try:
                tools.validate_reminder_text(title, "", one_time=True, kind="notify")
            except tools.ToolError:
                continue
            if note:
                try:
                    tools.validate_reminder_text(title, note, one_time=True, kind="notify")
                except tools.ToolError:
                    note = ""
            clean_args = {"title": title, "at": dt.strftime("%Y-%m-%d %H:%M")}
            if note:
                clean_args["note"] = note
        elif tool == "add_list_items":
            raw_items = args.get("items")
            if not isinstance(raw_items, list):
                continue
            items = [str(x).strip()[:200] for x in raw_items if str(x or "").strip()]
            if not items:
                continue
            due_raw = str(args.get("due") or "").strip()
            clean_args = {"list": records.normalize_list_name(str(args.get("list") or "待办")), "items": items[:3]}
            if due_raw:
                try:
                    parsed_due = records.parse_due(due_raw, user)
                    if parsed_due:
                        clean_args["due"] = parsed_due
                except ValueError:
                    pass
        elif tool == "add_expense":
            try:
                amt = float(args.get("amount"))
            except (TypeError, ValueError):
                continue
            amt = round(amt, 2)
            if not (0.01 <= amt <= 1_000_000):
                continue
            cat = str(args.get("category") or "其他").strip()
            clean_args = {
                "amount": amt,
                "category": cat if cat in records.CATEGORIES else "其他",
                "note": str(args.get("note") or "").strip()[:120],
            }
        elif tool == "bill_save":
            name = str(args.get("name") or "").strip()[:40]
            next_due = str(args.get("next_due") or "").strip()[:10]
            try:
                amt = round(float(args.get("amount")), 2)
                date.fromisoformat(next_due)
            except (TypeError, ValueError):
                continue
            if not name or not (0.01 <= amt <= 1_000_000):
                continue
            cycle = str(args.get("cycle") or "monthly").strip()
            if cycle not in money.CYCLES:
                cycle = "monthly"
            clean_args = {"name": name, "amount": amt, "cycle": cycle, "next_due": next_due}
            if args.get("category") in records.CATEGORIES:
                clean_args["category"] = args["category"]
            if args.get("remind_days_before") is not None:
                try:
                    rd = int(args["remind_days_before"])
                    if 0 <= rd <= 30:
                        clean_args["remind_days_before"] = rd
                except (TypeError, ValueError):
                    pass
            if args.get("note"):
                clean_args["note"] = str(args["note"]).strip()[:120]
        if clean_args is None or label in seen_labels:
            continue
        seen_labels.add(label)
        out.append({"tool": tool, "args": clean_args, "label": label})
    return out


def format_digest_body(chosen: list[dict], prop_items: list[dict], *, head: str) -> str:
    lines = [
        f"{i + 1}. {c['from']}：{c['subject'][:30]}" + (f"——{c['why']}" if c.get("why") else "")
        for i, c in enumerate(chosen[:5])
    ]
    text = head + "\n".join(lines)
    if prop_items:
        prop_lines = [f"- {it['label']}" for it in prop_items]
        text += "\n\n可以顺手帮你记下：\n" + "\n".join(prop_lines) + "\n回「好」我直接办好，也可以在小程序里勾选。"
    return text


async def scan_new(s: AsyncSession, user: User) -> dict:
    """拉取并筛选新邮件，返回统一结构；早报与白天定时巡检共用，避免重复拉取与重复扣费。"""
    acc = await mail.get_account(s, user)
    if acc is None or not acc.digest:
        return {"status": "skipped", "checked": False, "emails": [], "prop_items": [], "actions": []}
    now = utcnow()
    now_l = now_local(user.timezone)
    acc.last_checked_at = now  # 先记下检查时间与日期，出错也不在短时间内反复重试
    acc.last_digest_on = now_l.strftime("%Y-%m-%d")
    await s.commit()
    if await usage.over_limit(s, user, 0.8):
        return {"status": "over_limit", "checked": False, "emails": [], "prop_items": [], "actions": []}
    try:
        emails = await mail.digest_new(s, user, limit=20)
    except mail.MailError as e:
        await s.commit()
        log.info("用户 %s 邮箱整理失败：%s", user.id, e)
        return {"status": "error", "checked": False, "emails": [], "prop_items": [], "actions": []}
    emails = [m for m in emails if not _is_obvious_noise(m)]
    if not emails:
        await s.commit()
        return {"status": "empty", "checked": True, "emails": [], "prop_items": [], "actions": []}
    listing = "\n".join(
        f"{i + 1}. 发件人：{m['from']}｜标题：{m['subject']}｜时间：{m.get('date') or ''}｜摘要：{m['snippet']}"
        for i, m in enumerate(emails)
    )
    raw = await llm.complete(
        [{"role": "user", "content": PROMPT.format(now_str=now_l.strftime("%Y-%m-%d %H:%M"), emails=listing)}],
        model=llm.cheap_model(),
    )
    picks, raw_actions, parsed_ok = _parse_response(raw)
    if not parsed_ok:
        log.warning("用户 %s 邮箱整理返回无法解析的 JSON，保留 UID 水位以便重试", user.id)
        await s.rollback()
        await s.refresh(user)
        await usage.add(s, user, 1)
        await s.commit()
        return {"status": "error", "checked": False, "emails": [], "prop_items": [], "actions": []}
    await usage.add(s, user, 1)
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
        return {"status": "nothing", "checked": True, "emails": [], "prop_items": [], "actions": []}

    msg_actions: list[dict] = [{"type": "email_digest", "emails": chosen[:5]}]
    prop_items = _sanitize_actions(raw_actions, user)
    if prop_items:
        prop = Proposal(
            user_id=user.id,
            summary=f"从刚收到的邮件里提取了 {len(prop_items)} 件事，要我顺手办吗？",
            items=prop_items,
        )
        s.add(prop)
        await s.flush()
        msg_actions.append({"type": "proposal_created", "proposal": proposals.proposal_out(prop, user.timezone)})
    await s.commit()
    return {
        "status": "found",
        "checked": True,
        "emails": chosen[:5],
        "prop_items": prop_items,
        "actions": msg_actions,
    }


async def run(s: AsyncSession, user: User, *, is_morning: bool = False) -> str:
    res = await scan_new(s, user)
    if res["status"] != "found":
        return res["status"]
    now_l = now_local(user.timezone)
    chosen = res["emails"]
    prop_items = res["prop_items"]
    msg_actions = res["actions"]
    prefix = f"{user.user_title}，" if user.user_title else ""
    head = (
        f"{prefix}今天邮箱里要看的 {len(chosen)} 封：\n"
        if is_morning else f"{prefix}刚收到 {len(chosen)} 封要关注的邮件：\n"
    )
    text = format_digest_body(chosen, prop_items, head=head)
    mp_title = "今天要看的邮件" if is_morning else "新收到重要邮件"
    channel = await delivery.send_free(
        s, user, delivery.fit_oa(text, delivery.mp_link("在小程序里看", "pages/chat/index")), "pages/chat/index",
        {"title": mp_title, "time": now_l.strftime("%Y年%m月%d日 %H:%M"),
         "note": delivery.mp_snippet(chosen[0]["subject"]) or f"共 {len(chosen)} 封重要邮件"},
        actions=msg_actions, record_always=True,
    )
    if channel is None:
        await inbox.put(s, user, text)
    await s.commit()
    return f"sent:{channel or 'inbox'}"
