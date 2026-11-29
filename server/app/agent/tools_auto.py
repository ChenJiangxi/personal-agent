"""自动化：用户说「以后每次……就……」时建一条，之后它在后台自己办。"""

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..services import automations as auto
from .tools import _REPEAT_SCHEMA, ToolError, _fn

_TRIGGER = {
    "type": "object",
    "description": "什么时候办",
    "properties": {
        "type": {"type": "string", "enum": ["email", "expense", "saved", "schedule", "web_change"],
                 "description": "email 收到邮件 | expense 记了一笔账 | saved 收藏了东西 | schedule 定时 | "
                                "web_change 网页上某个东西变了（价格、库存、报名状态、公告），有变化才办"},
        "url": {"type": "string", "description": "web_change：要盯的网页"},
        "watch": {"type": "string", "description": "web_change：盯网页上的什么，如「这款书架的价格」「是否还有票」"},
        "condition": {"type": "string", "description": "web_change：满足才办，如「低于 900」；不填就是一变就办"},
        "every_hours": {"type": "integer", "minimum": 1, "maximum": 48, "description": "web_change：几小时看一次，默认 6"},
        "from": {"type": "string", "description": "email：发件人名字或地址包含的字，如「招商银行」"},
        "subject": {"type": "string", "description": "email：标题包含的字，如「账单」"},
        "category": {"type": "string", "description": "expense：只看这个类别"},
        "min_amount": {"type": "number", "description": "expense：金额至少多少元"},
        "tag": {"type": "string", "description": "saved：带这个标签"},
        "site": {"type": "string", "description": "saved：来源包含的字"},
        "repeat": _REPEAT_SCHEMA,
    },
    "required": ["type"],
}

TOOLS = [
    _fn(
        "automation_create",
        "建一条自动化：用户说「以后每次/只要/一……就……」「每周五帮我……」这类要你以后自己办的规则时用。"
        "只是到点提醒一句的用 create_reminder，不用这个。建之前把触发条件和要做的事想具体；"
        "tools 只列办这件事真正需要改数据的工具（查资料、读邮件这些不用列）。",
        {
            "title": {"type": "string", "description": "15 字以内，如「招行账单来了就记下」"},
            "trigger": _TRIGGER,
            "action": {"type": "string", "description": "触发后要做什么，写清楚，如「读出应还金额和还款日，记成固定支出，还款日前一天提醒我」"},
            "tools": {"type": "array", "items": {"type": "string", "enum": sorted(auto.ALLOWED)},
                      "description": "允许它在这条自动化里改数据的工具"},
        },
        ["title", "trigger", "action"],
    ),
    _fn("automation_list", "看用户已经建了哪些自动化、最近一次办得怎么样。", {}, []),
    _fn(
        "automation_update",
        "改一条自动化：暂停/打开、改规则、删掉。",
        {
            "automation_id": {"type": "integer"},
            "enabled": {"type": "boolean"},
            "title": {"type": "string"},
            "action": {"type": "string"},
            "trigger": _TRIGGER,
            "tools": {"type": "array", "items": {"type": "string", "enum": sorted(auto.ALLOWED)}},
            "delete": {"type": "boolean", "description": "true：删掉这条"},
        },
        ["automation_id"],
    ),
]

READONLY = {"automation_list"}


async def automation_create(s: AsyncSession, user: User, args: dict):
    try:
        a = await auto.create(s, user, args.get("title") or "", args.get("trigger") or {}, args.get("action") or "",
                              args.get("tools") or [])
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = auto.automation_out(a, user.timezone)
    hint = "建好了。告诉用户：以后" + out["trigger_text"] + "，你会自己办，办完发消息给他；在「我的 → 自动化」里能暂停"
    return {"ok": True, "automation_id": a.id, "trigger": out["trigger_text"], "hint": hint}, {
        "type": "automation_created", "automation": out}


async def automation_list(s: AsyncSession, user: User, args: dict):
    rows = await auto.list_for(s, user)
    last = await auto.last_runs(s, [a.id for a in rows])
    items = []
    for a in rows:
        o = auto.automation_out(a, user.timezone, last.get(a.id))
        items.append({"id": a.id, "title": a.title, "when": o["trigger_text"], "do": a.action, "enabled": a.enabled,
                      "runs": a.runs, "last": o["last_run"]})
    return {"ok": True, "items": items}, None


async def automation_update(s: AsyncSession, user: User, args: dict):
    try:
        a = await auto.get_own(s, user, args.get("automation_id"))
    except LookupError as e:
        raise ToolError(str(e)) from None
    if args.get("delete"):
        title = a.title
        await s.delete(a)
        await s.flush()
        return {"ok": True, "deleted": True}, {"type": "automation_deleted", "title": title}
    try:
        await auto.update_fields(s, user, a, enabled=args.get("enabled"), title=args.get("title"),
                                 action=args.get("action"), trigger=args.get("trigger"), tools=args.get("tools"))
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = auto.automation_out(a, user.timezone)
    return {"ok": True, "enabled": a.enabled, "trigger": out["trigger_text"]}, {
        "type": "automation_updated", "automation": out}


EXECUTORS = {"automation_create": automation_create, "automation_list": automation_list,
             "automation_update": automation_update}
