"""模型可调用的工具。每个执行函数返回 (给模型看的结果, 给前端的 action 或 None)。"""

import json
import logging
import re
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Occurrence, Reminder, User
from ..reminders.schedule import next_fire, normalize_repeat, repeat_text
from ..schemas import occurrence_out, reminder_out
from ..timeutil import human_time, local_to_utc, parse_local, utcnow

log = logging.getLogger(__name__)

_REPEAT_SCHEMA = {
    "type": "object",
    "description": "重复规则。一次性提醒不要填",
    "properties": {
        "freq": {"type": "string", "enum": ["daily", "weekly", "monthly", "hourly", "workdays", "yearly"],
                 "description": "workdays：中国法定工作日，自动跳过法定节假日、调休上班的周末照常提醒。用户说「工作日」就用它"},
        "every": {"type": "integer", "minimum": 1, "maximum": 24, "description": "freq=hourly 时必填：每几小时一次"},
        "time": {"type": "string", "description": "HH:MM，24 小时制"},
        "weekdays": {
            "type": "array",
            "items": {"type": "integer", "minimum": 1, "maximum": 7},
            "description": "freq=weekly 时必填，1=周一 … 7=周日。用户说「工作日」用 freq=workdays，不用 [1,2,3,4,5]",
        },
        "day": {"type": "integer", "minimum": 1, "maximum": 31, "description": "freq=monthly 或 yearly 时必填"},
        "month": {"type": "integer", "minimum": 1, "maximum": 12, "description": "freq=yearly 时必填（每年几月）"},
    },
    "required": ["freq", "time"],
}


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


TOOLS = [
    _fn(
        "create_reminder",
        "设一个提醒。一次性提醒填 at，重复提醒填 repeat，二选一。",
        {
            "title": {"type": "string", "description": "事项本身，10 字左右，如「上班打卡」「OPC 大赛报名」；不要写「今天/今晚/明天/后天」等相对日期词"},
            "at": {"type": "string", "description": "一次性提醒的本地时间，YYYY-MM-DD HH:MM"},
            "repeat": _REPEAT_SCHEMA,
            "note": {"type": "string", "description": "补充说明，可空；涉及截止或活动日期请写具体月日和时刻（如「12月20日 20:00 截止」），不要写「今天/今晚/明天/后天」"},
            "require_confirm": {"type": "boolean", "description": "是否需要用户回执，没回执会追问"},
            "kind": {
                "type": "string",
                "enum": ["notify", "agent"],
                "description": "notify 到点发提醒；agent 到点由你按 prompt 生成内容再发",
            },
            "prompt": {"type": "string", "description": "kind=agent 时到点要生成什么"},
            "remind_before_min": {"type": "integer", "minimum": 0, "maximum": 180,
                                  "description": "有开始时间的事，开始前几分钟先叫一次（开会 10、要出门的 30-60）；0 为不提前"},
            "before_note": {"type": "string", "description": "提前那次说什么，一句该准备的事，如「检查一下耳机和网络」"},
        },
        ["title"],
    ),
    _fn(
        "update_reminder",
        "修改已设好的提醒（改时间、改标题、改是否需要回执）。只传要改的字段；改成一次性就传 at，改成重复就传 repeat。",
        {
            "reminder_id": {"type": "integer", "description": "提醒编号，即 [r12] 里的 12"},
            "title": {"type": "string", "description": "事项本身，不要写「今天/今晚/明天/后天」等相对日期词"},
            "at": {"type": "string", "description": "YYYY-MM-DD HH:MM"},
            "repeat": _REPEAT_SCHEMA,
            "note": {"type": "string", "description": "补充说明；涉及截止或活动日期请写具体月日和时刻，不要写相对日期词"},
            "require_confirm": {"type": "boolean"},
            "prompt": {"type": "string"},
            "remind_before_min": {"type": "integer", "minimum": 0, "maximum": 180,
                                  "description": "有开始时间的事，开始前几分钟先叫一次（开会 10、要出门的 30-60）；0 为不提前"},
            "before_note": {"type": "string", "description": "提前那次说什么，一句该准备的事，如「检查一下耳机和网络」"},
        },
        ["reminder_id"],
    ),
    _fn(
        "cancel_reminder",
        "取消一个提醒，以后不再触发。",
        {"reminder_id": {"type": "integer"}},
        ["reminder_id"],
    ),
    _fn(
        "confirm_occurrence",
        "用户表示某次提醒的事已经做完。",
        {"occurrence_id": {"type": "integer", "description": "即 [o88] 里的 88"}},
        ["occurrence_id"],
    ),
    _fn(
        "snooze_occurrence",
        "过一会儿再提醒这一次。",
        {
            "occurrence_id": {"type": "integer"},
            "minutes": {"type": "integer", "minimum": 1, "maximum": 1440},
        },
        ["occurrence_id", "minutes"],
    ),
    _fn(
        "update_settings",
        "改用户设置：追问间隔和次数、是否主动跟进、所在城市、怎么称呼用户，以及早报、晚间小结、主动消息和免打扰的开关与时间。",
        {
            "nag_interval_min": {"type": "integer", "minimum": 1, "maximum": 240, "description": "没确认时隔几分钟追问"},
            "nag_max": {"type": "integer", "minimum": 0, "maximum": 5, "description": "最多追问几次，0 为不追问"},
            "followups": {"type": "boolean", "description": "是否允许你主动跟进；用户说「别老问我」时设 false"},
            "city": {"type": "string", "description": "用户所在城市，查天气用"},
            "user_title": {"type": "string", "maxLength": 8,
                           "description": "用户希望你怎么称呼他，如「老大」「小王」；用户说别这么叫了就传空字符串"},
            "briefing": {"type": "boolean", "description": "是否开启每天早报"},
            "briefing_time": {"type": "string", "description": "早报时间，HH:MM（24 小时制，如 08:00）"},
            "reflection": {"type": "boolean", "description": "是否开启每晚小结/复盘"},
            "reflection_time": {"type": "string", "description": "晚间小结时间，HH:MM（24 小时制，如 21:30）"},
            "proactive": {"type": "boolean", "description": "是否允许平时主动发提示消息"},
            "quiet_start": {"type": "string", "description": "免打扰开始时间，HH:MM（如 23:00）"},
            "quiet_end": {"type": "string", "description": "免打扰结束时间，HH:MM（如 08:00）"},
        },
        [],
    ),
]


class ToolError(Exception):
    pass


_REL_TODAY = re.compile(r"今天|今晚|今日|今早|今夜|今晨|当天|当晚")
_REL_TOMORROW = re.compile(r"明天|明晚|明日|明早|次日")
_REL_AFTER = re.compile(r"后天|后晚|后日|大后天")
_REL_DAY = re.compile(r"今天|今晚|今日|今早|今夜|今晨|当天|当晚|明天|明晚|明日|明早|次日|后天|后晚|后日|大后天")


def validate_reminder_text(title: str, note: str, *, one_time: bool, kind: str = "notify") -> None:
    """拦截提醒文案里的相对日期冲突，并禁止一次性普通提醒写入相对日期词。"""
    combined = f"{title}\n{note}"
    groups = sum(1 for pat in (_REL_TODAY, _REL_TOMORROW, _REL_AFTER) if pat.search(combined))
    if groups >= 2:
        raise ToolError("提醒标题和备注里出现了互相矛盾的相对日期词（如「今晚」与「明天」），请改成具体月日和时刻（如「12月20日 20:00 截止」）后重试")
    if one_time and kind == "notify" and (_REL_DAY.search(title) or _REL_DAY.search(note)):
        raise ToolError("一次性提醒的 title 和 note 不要写「今天/今晚/明天/后天」等相对日期词（提前提醒或改期时容易语义矛盾），请 title 只写事项本身、note 写具体月日和时刻（如「12月20日 20:00 截止」）后重试")


def _when(at: str, tz: str):
    try:
        when = local_to_utc(parse_local(at), tz)
    except ValueError as e:
        raise ToolError(str(e)) from None
    if when <= utcnow() - timedelta(minutes=1):
        raise ToolError(f"{at} 已经过去了，请换一个将来的时间")
    return when


def _apply_schedule(r: Reminder, at: str | None, repeat: dict | None) -> None:
    if at and repeat:
        raise ToolError("at 和 repeat 只能填一个")
    if repeat:
        try:
            r.repeat = normalize_repeat(repeat)
        except ValueError as e:
            raise ToolError(str(e)) from None
        r.at = None
        r.next_fire_at = next_fire(r.repeat, r.timezone, utcnow())
    elif at:
        r.repeat = None
        r.at = _when(at, r.timezone)
        r.next_fire_at = r.at
    r.status = "active"


def parse_id(val, prefix: str = "") -> int | None:
    """把模型传入的整数或带前缀字符串（如 'a12'、'[r12]'、'l5'）安全解析为正整数，失败返回 None。"""
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    s = str(val).strip().strip("[]")
    if prefix:
        s = s.lstrip(prefix.lower() + prefix.upper())
    return int(s) if s.isdigit() and int(s) > 0 else None


async def _own(s: AsyncSession, model, obj_id, user: User):
    pid = parse_id(obj_id, "ro")
    obj = await s.get(model, pid) if pid is not None else None
    if obj is None or obj.user_id != user.id:
        raise ToolError(f"找不到编号 {obj_id}")
    return obj


def _apply_lead(r: Reminder, args: dict) -> None:
    """开始前先叫一次。离开始已经不到提前量的（比如 14:55 设 15:00 的会、提前 10 分钟），这一次就不提前叫了。"""
    if args.get("remind_before_min") is not None:
        r.lead_min = max(0, min(180, int(args["remind_before_min"])))
    if args.get("before_note") is not None:
        r.lead_note = str(args["before_note"]).strip()[:200]
    if r.lead_min and r.next_fire_at and r.next_fire_at - timedelta(minutes=r.lead_min) <= utcnow():
        r.lead_sent_for = r.next_fire_at


async def create_reminder(s, user, args):
    at, repeat = args.get("at"), args.get("repeat")
    if not at and not repeat:
        raise ToolError("要么给 at（一次性），要么给 repeat（重复）")
    kind = args.get("kind") or "notify"
    from ..services.automations import in_run

    if kind == "agent" and in_run.get():
        raise ToolError("自动化里只能设普通提醒（到点提醒一句），不能设到点由你生成内容的提醒")
    from ..services import membership

    if kind == "agent" and not membership.is_member(user):
        raise ToolError("到点替用户查好内容再发（kind=agent）是会员功能；可以改设普通提醒，并告诉用户开通会员后能用")
    r = Reminder(
        user_id=user.id,
        title=(args.get("title") or "提醒").strip()[:100],
        note=(args.get("note") or "").strip(),
        kind=kind if kind in ("notify", "agent") else "notify",
        prompt=(args.get("prompt") or "").strip(),
        timezone=user.timezone,
        require_confirm=bool(args.get("require_confirm", kind != "agent")),
    )
    if r.kind == "agent" and not r.prompt:
        raise ToolError("kind=agent 需要 prompt")
    validate_reminder_text(r.title, r.note, one_time=not bool(repeat), kind=r.kind)
    _apply_schedule(r, at, repeat)
    _apply_lead(r, args)
    s.add(r)
    await s.flush()
    out = reminder_out(r)
    return (
        {"ok": True, "reminder_id": r.id, "rule": repeat_text(r.repeat) or "一次性",
         "next": human_time(r.next_fire_at, user.timezone)},
        {"type": "reminder_created", "reminder": out},
    )


async def update_reminder(s, user, args):
    r = await _own(s, Reminder, args.get("reminder_id"), user)
    if r.status == "cancelled":
        raise ToolError("这个提醒已经取消了")
    if args.get("title") is not None or args.get("note") is not None:
        next_title = str(args["title"]).strip() if args.get("title") is not None else r.title
        next_note = str(args["note"]).strip() if args.get("note") is not None else r.note
        next_one_time = not bool(args.get("repeat")) if (args.get("at") or args.get("repeat")) else (r.repeat is None)
        validate_reminder_text(next_title, next_note, one_time=next_one_time, kind=r.kind)
    for key in ("title", "note", "prompt"):
        if args.get(key) is not None:
            val = str(args[key]).strip()
            setattr(r, key, val[:100] if key == "title" else val)
    if args.get("require_confirm") is not None:
        r.require_confirm = bool(args["require_confirm"])
    if args.get("at") or args.get("repeat"):
        _apply_schedule(r, args.get("at"), args.get("repeat"))
    _apply_lead(r, args)
    await s.flush()
    return (
        {"ok": True, "rule": repeat_text(r.repeat) or "一次性", "next": human_time(r.next_fire_at, user.timezone)},
        {"type": "reminder_updated", "reminder": reminder_out(r)},
    )


async def cancel_reminder(s, user, args):
    from sqlalchemy import update

    r = await _own(s, Reminder, args.get("reminder_id"), user)
    r.status = "cancelled"
    r.next_fire_at = None
    await s.execute(
        update(Occurrence)
        .where(Occurrence.reminder_id == r.id, Occurrence.status.in_(("pending", "sent")))
        .values(status="cancelled", next_nag_at=None)
    )
    await s.flush()
    return {"ok": True}, {"type": "reminder_cancelled", "reminder": reminder_out(r)}


async def confirm(s: AsyncSession, user: User, occ: Occurrence) -> Occurrence:
    """确认一次提醒。小程序按钮和模型工具共用。习惯提醒顺带打卡；别人帮设的通知对方。"""
    if occ.status != "confirmed":
        occ.status = "confirmed"
        occ.confirmed_at = utcnow()
        occ.next_nag_at = None
        await s.flush()
        r = await s.get(Reminder, occ.reminder_id)
        if r is not None and r.habit_id:
            from ..models import Habit
            from ..services import records

            h = await s.get(Habit, r.habit_id)
            if h is not None:
                await records.checkin(s, user, h)
        if r is not None and r.watcher_user_id:
            from ..services import invites

            await invites.notify_watcher(s, r, occ, "confirmed")
    return occ


async def snooze(s: AsyncSession, user: User, occ: Occurrence, minutes: int) -> Occurrence:
    occ.status = "pending"
    occ.scheduled_at = utcnow() + timedelta(minutes=int(minutes))
    occ.next_nag_at = None
    occ.nag_count = 0
    await s.flush()
    return occ


async def confirm_occurrence(s, user, args):
    occ = await _own(s, Occurrence, args.get("occurrence_id"), user)
    await confirm(s, user, occ)
    r = await s.get(Reminder, occ.reminder_id)
    return {"ok": True, "title": r.title}, {
        "type": "occurrence_confirmed",
        "occurrence": occurrence_out(occ, r, user.timezone),
    }


async def snooze_occurrence(s, user, args):
    occ = await _own(s, Occurrence, args.get("occurrence_id"), user)
    minutes = max(1, min(1440, int(args.get("minutes") or 10)))
    await snooze(s, user, occ, minutes)
    r = await s.get(Reminder, occ.reminder_id)
    return {"ok": True, "next": human_time(occ.scheduled_at, user.timezone)}, {
        "type": "occurrence_snoozed",
        "occurrence": occurrence_out(occ, r, user.timezone),
    }


_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _hhmm(val: str, label: str) -> str:
    s = str(val).strip()
    if not _HHMM_RE.match(s):
        raise ToolError(f"{label}时间格式不对：{s}，要 24 小时制 HH:MM（如 08:00）")
    return s


async def update_settings(s, user, args):
    if args.get("nag_interval_min") is not None:
        user.nag_interval_min = max(1, min(240, int(args["nag_interval_min"])))
    if args.get("nag_max") is not None:
        user.nag_max = max(0, min(5, int(args["nag_max"])))
    if args.get("followups") is not None:
        user.followups_enabled = bool(args["followups"])
    if args.get("city"):
        from ..services.settings import set_city

        try:
            await set_city(user, str(args["city"]))
        except ValueError as e:
            raise ToolError(str(e)) from None
    if args.get("user_title") is not None:
        user.user_title = str(args["user_title"]).strip()[:8] or None
    if args.get("briefing") is not None:
        user.briefing_enabled = bool(args["briefing"])
    if args.get("briefing_time"):
        user.briefing_time = _hhmm(args["briefing_time"], "早报")
    if args.get("reflection") is not None:
        user.reflection_enabled = bool(args["reflection"])
    if args.get("reflection_time"):
        user.reflection_time = _hhmm(args["reflection_time"], "晚间小结")
    if args.get("proactive") is not None:
        user.proactive_enabled = bool(args["proactive"])
    if args.get("quiet_start"):
        user.quiet_start = _hhmm(args["quiet_start"], "免打扰开始")
    if args.get("quiet_end"):
        user.quiet_end = _hhmm(args["quiet_end"], "免打扰结束")
    await s.flush()
    return {
        "ok": True,
        "nag_interval_min": user.nag_interval_min,
        "nag_max": user.nag_max,
        "followups": user.followups_enabled,
        "city": user.city,
        "user_title": user.user_title or "",
        "briefing": user.briefing_enabled,
        "briefing_time": user.briefing_time,
        "reflection": user.reflection_enabled,
        "reflection_time": user.reflection_time,
        "proactive": user.proactive_enabled,
        "quiet_start": user.quiet_start,
        "quiet_end": user.quiet_end,
    }, None


_EXECUTORS = {
    "create_reminder": create_reminder,
    "update_reminder": update_reminder,
    "cancel_reminder": cancel_reminder,
    "confirm_occurrence": confirm_occurrence,
    "snooze_occurrence": snooze_occurrence,
    "update_settings": update_settings,
}


from . import (  # noqa: E402  扩展工具，放在文件末尾避免循环导入
    mcp_tools, tools_auto, tools_compute, tools_daily, tools_health, tools_home, tools_life, tools_mind, tools_more,
    tools_work,
)

_MODULES = (tools_more, tools_mind, tools_work, tools_life, tools_home, tools_compute, tools_auto, tools_daily, tools_health)
for _m in _MODULES:
    TOOLS += _m.TOOLS
    _EXECUTORS.update(_m.EXECUTORS)
READONLY = set().union(*(_m.READONLY for _m in _MODULES))
# 定时生成内容（每日简报、跟进、后台任务）时只给只读工具
READONLY_TOOLS = [t for t in TOOLS if t["function"]["name"] in READONLY]
# 后台回顾只能动记忆和技能
REVIEW_TOOLS = [t for t in TOOLS if t["function"]["name"] in tools_mind.REVIEW | {"person_save", "person_find"}]
# 不改数据、也不需要确认的工具
_FREE = READONLY | {"propose_actions", "decide_proposal"} | tools_life.FREE | tools_life.FREE_EXTRA
# 一定要先出确认卡片、用户点头后才能执行的工具（替你联系别人、替你发邮件）
GATED = {"create_invite"} | tools_life.GATED


def all_tools() -> list[dict]:
    """对话用：内置工具 + 已接入的 MCP 工具。"""
    return TOOLS + mcp_tools.defs()


def readonly_tools() -> list[dict]:
    """定时内容、后台任务用：只读内置工具 + 标了 read_only 的 MCP 服务。"""
    return READONLY_TOOLS + mcp_tools.defs(read_only=True)


def can_propose(name: str) -> bool:
    if mcp_tools.known(name):
        return not mcp_tools.is_read_only(name)
    return name in _EXECUTORS and name not in READONLY and name not in ("propose_actions", "decide_proposal")


RESULT_CAP = 8000  # 单次工具结果最多给模型看多少字，超了把最长的字段截短


def fit_result(result: dict) -> dict:
    """工具结果太长（网页全文、代码输出、长邮件）时截短，免得一个结果把上下文撑满。"""
    dump = lambda r: json.dumps(r, ensure_ascii=False, default=str)  # noqa: E731
    text = dump(result)
    if len(text) <= RESULT_CAP:
        return result
    r = dict(result)
    for _ in range(8):
        over = len(dump(r)) - RESULT_CAP
        strs = [(k, v) for k, v in r.items() if isinstance(v, str) and len(v) > 400]
        if over <= 0 or not strs:
            break
        k, v = max(strs, key=lambda kv: len(kv[1]))
        r[k] = v[: max(300, len(v) - over - 60)] + "…（太长，截短了）"
    if len(dump(r)) > RESULT_CAP:
        return {"ok": result.get("ok", True), "truncated": True, "preview": text[: RESULT_CAP - 200] + "…"}
    r["truncated"] = True
    return r


async def execute(
    s: AsyncSession, user: User, name: str, raw_args: str, *, confirmed: bool = False, gate_writes: bool = False
) -> tuple[dict, dict | None]:
    """confirmed：从确认卡片执行；gate_writes：这一轮的事来自图片或文件，改数据前必须先问。
    每次调用记一行 ToolCall（成没成、多久），结果太长截短。"""
    import time

    from .. import tracing

    t0 = time.monotonic()
    result, action = await _execute(s, user, name, raw_args, confirmed=confirmed, gate_writes=gate_writes)
    ms = int((time.monotonic() - t0) * 1000)
    ok = bool(result.get("ok", True))
    tracing.add_tool(name, ok, ms, "" if ok else str(result.get("error") or "")[:300])
    try:
        from ..models import ToolCall

        s.add(ToolCall(user_id=user.id, name=name[:80], ok=ok, ms=ms))
        await s.commit()
    except Exception:  # noqa: BLE001  记录失败不影响工具本身
        log.warning("工具调用记录没写进去：%s", name)
        await _rollback(s, user)
    return fit_result(result), action


async def _execute(s: AsyncSession, user: User, name: str, raw_args: str, *, confirmed: bool, gate_writes: bool):
    import asyncio

    from . import registry

    if mcp_tools.known(name):
        return await _execute_mcp(s, user, name, raw_args, confirmed=confirmed)
    fn = _EXECUTORS.get(name)
    if fn is None:
        return {"ok": False, "error": f"没有 {name} 这个工具"}, None
    from ..services import membership

    blocked = membership.tool_blocked(user, name)
    if blocked:
        return {"ok": False, "error": blocked, "member_only": True}, None
    if not confirmed and (name in GATED or (gate_writes and name not in _FREE)):
        return {"ok": False, "error": "这件事要先用 propose_actions 列出来，等用户点头再办"}, None
    try:
        args = json.loads(raw_args or "{}")
        if not isinstance(args, dict):
            raise ValueError
    except ValueError:
        return {"ok": False, "error": "参数不是合法的 JSON 对象"}, None
    try:
        result, action = await asyncio.wait_for(fn(s, user, args), registry.timeout_of(name))
        if action:
            from ..services import activities

            act = await activities.record(s, user, action)
            # 以下划线开头的字段只给「做过的事」记撤销用（如改文档前的全文），不发给前端
            action = {k: v for k, v in action.items() if not k.startswith("_")}
            if act is not None and act.kind in activities.UNDOABLE:
                action["activity_id"] = act.id  # 聊天卡片上「撤销」用
            if isinstance(action.get("reminder"), dict):
                from ..services import deliverability

                await deliverability.annotate(s, user, [action["reminder"]])  # 到点能不能送到
        await s.commit()
        return result, action
    except ToolError as e:
        await _rollback(s, user)
        return {"ok": False, "error": str(e)}, None
    except TimeoutError:
        await _rollback(s, user)
        log.warning("工具 %s 超时", name)
        return {"ok": False, "error": f"超过 {int(registry.timeout_of(name))} 秒没办完，停了。可以换个办法或者少做一点再试"}, None
    except Exception as e:  # noqa: BLE001
        await _rollback(s, user)
        log.exception("工具 %s 执行出错", name)
        return {"ok": False, "error": f"执行出错：{e.__class__.__name__}"}, None


async def _execute_mcp(s: AsyncSession, user: User, name: str, raw_args: str, *, confirmed: bool):
    read_only = mcp_tools.is_read_only(name)
    if not read_only and not confirmed:
        return {"ok": False, "error": "这是外部服务的操作，要先用 propose_actions 列出来，等用户点头再办"}, None
    try:
        args = json.loads(raw_args or "{}")
        if not isinstance(args, dict):
            raise ValueError
    except ValueError:
        return {"ok": False, "error": "参数不是合法的 JSON 对象"}, None
    result = await mcp_tools.call(user.id, name, args)
    if not read_only and result.get("ok"):
        from ..services import activities

        await activities.record(s, user, {"type": "mcp_called", "server": mcp_tools.server_of(name), "tool": name})
        await s.commit()
    return result, None


async def _rollback(s: AsyncSession, user: User) -> None:
    # rollback 会让会话里的对象过期；异步下再读属性会隐式查库报错，所以立刻重新加载 user
    await s.rollback()
    await s.refresh(user)
