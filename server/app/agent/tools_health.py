"""健康记录：指标、体检单、饮食、用药。只做记录和解读，不诊断、不建议用药。"""

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Attachment, Medication, User
from ..services import health
from .tools import ToolError, _fn

TOOLS = [
    _fn(
        "health_log",
        "记一条健康指标：体重、血压、血糖、心率、睡眠、体温。用户说「血压 128/82」「今天 62.5 公斤」「昨晚睡了 6 小时」时用。",
        {
            "kind": {"type": "string", "enum": list(health.KINDS)},
            "value": {"type": "number", "description": "血压填高压（收缩压）"},
            "value2": {"type": "number", "description": "血压的低压（舒张压）"},
            "at": {"type": "string", "description": "测量时间 YYYY-MM-DD HH:MM，默认现在"},
            "note": {"type": "string"},
        },
        ["kind", "value"],
    ),
    _fn(
        "lab_report_import",
        "把体检单、化验单（用户发来的图片或 PDF）抄成指标存进健康档案，标出偏高偏低，写一段白话解读。只做参考，不下诊断。",
        {"attachment_id": {"type": "integer"}, "title": {"type": "string", "description": "可空，如「2026 年度体检」"}},
        ["attachment_id"],
    ),
    _fn(
        "meal_log",
        "记一餐吃了什么，估算热量（粗估）。用户说「午饭吃了牛肉面」或发来饭菜照片说「记一下」时用。",
        {
            "text": {"type": "string", "description": "吃了什么"},
            "attachment_id": {"type": "integer", "description": "饭菜照片"},
            "meal": {"type": "string", "enum": list(health.MEALS)},
            "at": {"type": "string", "description": "YYYY-MM-DD HH:MM，默认现在"},
        },
        [],
    ),
    _fn(
        "medication_add",
        "记一种在吃的药，按时间建每日吃药提醒（没确认会追问）。",
        {
            "name": {"type": "string"}, "dose": {"type": "string", "description": "如「1 片」「5ml」"},
            "times": {"type": "array", "items": {"type": "string"}, "description": "每天几点吃，HH:MM"},
            "note": {"type": "string", "description": "如「饭后」"},
        },
        ["name", "times"],
    ),
    _fn("medication_stop", "停掉一种药：取消它的吃药提醒。", {"medication_id": {"type": "integer"}}, ["medication_id"]),
    _fn("health_overview", "看用户的健康记录：最近的指标和趋势、体检单、今天吃了什么、在吃的药、步数。", {}, []),
]

READONLY = {"health_overview"}


def _err(e: Exception) -> ToolError:
    return ToolError(str(e))


async def health_log(s: AsyncSession, user: User, args: dict):
    try:
        m = await health.add_metric(s, user, args.get("kind") or "", args.get("value"), args.get("value2"),
                                    args.get("at"), args.get("note") or "")
    except health.HealthError as e:
        raise _err(e) from None
    out = health.metric_out(m, user.timezone)
    return {"ok": True, "recorded": out["text"]}, {"type": "health_logged", "metric": out}


async def _att(s: AsyncSession, user: User, aid) -> Attachment:
    from .tools import parse_id

    pid = parse_id(aid, "a")
    a = await s.get(Attachment, pid) if pid is not None else None
    if a is None or a.user_id != user.id:
        raise ToolError(f"找不到附件 {aid}")
    return a


async def lab_report_import(s: AsyncSession, user: User, args: dict):
    att = await _att(s, user, args.get("attachment_id"))
    try:
        r = await health.import_report(s, user, att, args.get("title") or "")
    except health.HealthError as e:
        raise _err(e) from None
    out = health.report_out(r, user.timezone, att)
    return {"ok": True, "title": out["title"], "abnormal": [x for x in out["items"] if x.get("flag") in ("high", "low")][:20],
            "summary": out["summary"], "hint": "把偏高偏低的几项和解读用两三句话告诉用户，提醒这只是参考、以医生为准"}, {
        "type": "lab_report_saved", "report": {k: v for k, v in out.items() if k != "items"}}


async def meal_log(s: AsyncSession, user: User, args: dict):
    att = await _att(s, user, args["attachment_id"]) if args.get("attachment_id") else None
    try:
        m = await health.log_meal(s, user, text=args.get("text") or "", att=att, meal=args.get("meal") or "", at=args.get("at"))
    except health.HealthError as e:
        raise _err(e) from None
    out = health.meal_out(m, user.timezone)
    return {"ok": True, "meal": out["meal_text"], "kcal": m.kcal, "items": m.items,
            "hint": "热量是粗估，说一句就行"}, {"type": "meal_logged", "meal": out}


async def medication_add(s: AsyncSession, user: User, args: dict):
    try:
        m = await health.add_medication(s, user, args.get("name") or "", args.get("dose") or "", args.get("times") or [],
                                        args.get("note") or "")
    except health.HealthError as e:
        raise _err(e) from None
    out = health.medication_out(m)
    return {"ok": True, "times": m.times}, {"type": "medication_added", "medication": out}


async def medication_stop(s: AsyncSession, user: User, args: dict):
    try:
        m = await s.get(Medication, int(args.get("medication_id") or 0))
    except (TypeError, ValueError):
        m = None
    if m is None or m.user_id != user.id:
        raise ToolError("找不到这种药")
    await health.stop_medication(s, user, m)
    return {"ok": True}, {"type": "medication_stopped", "medication": health.medication_out(m)}


async def health_overview(s: AsyncSession, user: User, args: dict):
    o = await health.overview(s, user)
    return {"ok": True, **o}, None


EXECUTORS = {
    "health_log": health_log, "lab_report_import": lab_report_import, "meal_log": meal_log,
    "medication_add": medication_add, "medication_stop": medication_stop, "health_overview": health_overview,
}
