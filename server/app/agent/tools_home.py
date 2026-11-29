"""第五批工具：专属页面、预算和固定支出、家庭共享清单。由 tools.py 在末尾导入并注册。

执行函数签名同 tools.py：(s, user, args) -> (给模型的结果, 给前端的 action)。
"""

from ..services import family, money, records, spaces
from .tools import ToolError, _fn

_BLOCK = {
    "type": "object",
    "description": (
        "页面里的一块。type 和字段：heading{text}；text{text，可用简单 Markdown}；countdown{title,date YYYY-MM-DD}；"
        "checklist{title,items:[文字]}；table{title,columns:[列名],rows:[[格子]]}；contacts{title,items:[{name,phone,note}]}；"
        "links{title,items:[{title,url}]}；notes{title,text}（用户自己能改）；"
        "实时数据块（打开时现取）：list{title,list 清单名}；reminders{title,keyword 提醒标题里的词}；goal{goal_id}；"
        "dates{title}（快到的生日纪念日）；saved{title,tag 收藏的标签或关键词}；docs{title,keyword}；money{title}（本月花费、预算、快到期的固定支出）"
    ),
    "properties": {
        "type": {"type": "string", "enum": list(spaces.STATIC + spaces.LIVE)},
        "title": {"type": "string"}, "text": {"type": "string"}, "date": {"type": "string"},
        "items": {"type": "array", "description": "checklist 用文字数组；contacts、links 用对象数组"},
        "columns": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
        "list": {"type": "string"}, "keyword": {"type": "string"}, "tag": {"type": "string"},
        "goal_id": {"type": "integer"},
    },
    "required": ["type"],
}

TOOLS = [
    _fn(
        "space_create",
        "给用户搭一个专属页面，把一件持续一段时间的事需要的东西放在一页上：搬家、装修、孩子上学、婚礼、旅行、备孕、求职、照顾生病的家人……"
        "先想清楚这件事要看什么、要勾什么、要联系谁，用 6-12 块组织好；用户已有的清单、目标、提醒、收藏用实时数据块引用，别抄一份。"
        "只是一两件事就用提醒或清单，不要建页面。",
        {
            "title": {"type": "string", "description": "短，如「搬家」「朵朵上小学」"},
            "icon": {"type": "string", "enum": list(spaces.ICONS)},
            "description": {"type": "string", "description": "一句话，如「12 月 20 日搬到浦东」"},
            "blocks": {"type": "array", "items": _BLOCK},
        },
        ["title", "blocks"],
    ),
    _fn(
        "space_update",
        "改专属页面：加块、改块、删块、往待办里加项、勾掉待办、改标题。改之前先用 space_read 看块的 id。",
        {
            "space_id": {"type": "string", "description": "如 sp3"},
            "add_blocks": {"type": "array", "items": _BLOCK},
            "after_block_id": {"type": "string", "description": "新块插在这一块后面；不填加在最后"},
            "update_blocks": {"type": "array", "items": {"type": "object"},
                              "description": "[{id, 要改的字段…}]，给出的字段整体替换"},
            "remove_block_ids": {"type": "array", "items": {"type": "string"}},
            "add_items": {"type": "array", "items": {"type": "object"},
                          "description": "[{block_id, items:[文字]}]，往 checklist 里加"},
            "check": {"type": "array", "items": {"type": "object"},
                      "description": "[{block_id, item: 项的 id 或文字, done}]"},
            "title": {"type": "string"}, "description": {"type": "string"},
            "icon": {"type": "string", "enum": list(spaces.ICONS)},
        },
        ["space_id"],
    ),
    _fn("space_read", "看一个专属页面的结构（每块的 id、类型、待办项）。不给 space_id 就列出所有页面。", {
        "space_id": {"type": "string"},
    }, []),
    _fn(
        "budget_set",
        "设每月预算。category 写「总」是总预算，否则是某个记账分类。amount 为 0 表示取消。",
        {"category": {"type": "string", "enum": ["总", *records.CATEGORIES]},
         "amount": {"type": "number"}},
        ["amount"],
    ),
    _fn(
        "bill_save",
        "记下或修改一项固定支出：房租、房贷、物业费、宽带、话费、保险、会员订阅、学费……按名字找到就改。"
        "到期前会提醒用户；auto_renew=true 的（自动续费、自动扣款）到期自动顺延并记一笔账。",
        {
            "name": {"type": "string"},
            "amount": {"type": "number", "description": "每期多少元"},
            "cycle": {"type": "string", "enum": list(money.CYCLES)},
            "next_due": {"type": "string", "description": "下一次交费或扣款的日期 YYYY-MM-DD"},
            "category": {"type": "string", "enum": records.CATEGORIES},
            "auto_renew": {"type": "boolean"},
            "remind_days_before": {"type": "integer", "minimum": 0, "maximum": 30, "description": "提前几天提醒，默认 1"},
            "note": {"type": "string"},
        },
        ["name"],
    ),
    _fn("bill_paid", "用户说某项固定支出交过了：顺延到下一期，默认同时记一笔账。", {
        "name": {"type": "string"},
        "record_expense": {"type": "boolean", "description": "是否记账，默认 true"},
    }, ["name"]),
    _fn("money_overview", "看本月花了多少、各分类预算用到多少、固定支出和下次扣款日、每月固定支出合计。", {}, []),
    _fn(
        "share_list",
        "把一个清单共享给家人（家里的购物清单、周末去哪），之后家人往里加、勾掉，大家都看得到。用户还没有家庭时会提示他先建。",
        {"list": {"type": "string"}},
        ["list"],
    ),
]

TOOLS.append(_fn(
    "bill_import",
    "读用户发来的微信或支付宝账单（csv、xlsx，或带密码的 zip），找出自动续费、包月这类周期扣费。"
    "结果只是候选，不会自动记：把用户想要的用 propose_actions 列成 bill_save（auto_renew=true、remind_days_before=2）给他点头。",
    {"attachment_id": {"type": "integer"}, "password": {"type": "string", "description": "zip 的解压密码（微信在服务通知里、支付宝在短信里）"}},
    ["attachment_id"],
))

READONLY = {"space_read", "money_overview", "bill_import"}


async def space_create(s, user, args):
    try:
        sp = await spaces.create(s, user, args.get("title") or "", args.get("blocks") or [],
                                 icon=args.get("icon") or "star", description=args.get("description") or "")
    except spaces.SpaceError as e:
        raise ToolError(str(e)) from None
    out = await spaces.space_out(s, user, sp)
    return {"ok": True, "space": out, "structure": spaces.describe(sp),
            "hint": "页面搭好了，回复一两句说里面有什么、可以钉到「资料」页上"}, {"type": "space_created", "space": out}


async def space_update(s, user, args):
    try:
        sp = await spaces.get_own(s, user, args.get("space_id"))
        changes = spaces.update(sp, args)
    except spaces.SpaceError as e:
        raise ToolError(str(e)) from None
    await s.flush()
    out = await spaces.space_out(s, user, sp)
    return {"ok": True, "space": out, "structure": spaces.describe(sp)}, {
        "type": "space_updated", "space": out, "changes": changes[:8]}


async def space_read(s, user, args):
    if not args.get("space_id"):
        rows = await spaces.list_spaces(s, user)
        return {"ok": True, "spaces": [spaces.describe(sp).split("\n", 1)[0] for sp in rows] or ["（还没有）"]}, None
    try:
        sp = await spaces.get_own(s, user, args.get("space_id"))
    except spaces.SpaceError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, "structure": spaces.describe(sp)}, None


async def budget_set(s, user, args):
    try:
        b = await money.set_budget(s, user, args.get("category") or money.TOTAL, args.get("amount"))
    except ValueError as e:
        raise ToolError(str(e)) from None
    if b is None:
        return {"ok": True, "hint": "预算取消了"}, None
    out = money.budget_out(b, await money.month_spent(s, user))
    return {"ok": True, "budget": out}, {"type": "budget_set", "budget": out}


async def bill_save(s, user, args):
    try:
        b, created = await money.save_bill(
            s, user, args.get("name") or "", amount=args.get("amount"), cycle=args.get("cycle"),
            next_due=args.get("next_due"), category=args.get("category"), auto_renew=args.get("auto_renew"),
            remind_days_before=args.get("remind_days_before"), note=args.get("note"))
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = money.bill_out(b, user)
    return {"ok": True, "bill": out, "created": created}, {"type": "bill_saved", "bill": out, "created": created}


async def bill_paid(s, user, args):
    b = await money.find_bill(s, user, args.get("name") or "")
    if b is None:
        raise ToolError("没找到这项固定支出")
    try:
        await money.mark_paid(s, user, b, args.get("record_expense", True) is not False)
    except ValueError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, "bill": money.bill_out(b, user)}, None


async def money_overview(s, user, args):
    return {"ok": True, **await money.overview(s, user)}, None


async def share_list(s, user, args):
    try:
        sl = await family.share_list(s, user, args.get("list") or "")
    except family.FamilyError as e:
        raise ToolError(str(e)) from None
    f = await family.family_of(s, user)
    return {"ok": True}, {"type": "list_shared", "list": sl.name, "family": f.name if f else ""}


async def bill_import(s, user, args):
    from .. import media
    from ..models import Attachment
    from ..services import billimport

    try:
        att = await s.get(Attachment, int(args.get("attachment_id") or 0))
    except (TypeError, ValueError):
        att = None
    if att is None or att.user_id != user.id:
        raise ToolError("找不到这个文件")
    data = media.read_bytes(att)
    if data is None:
        raise ToolError("原文件已经过了保留期，重新发一次")
    try:
        r = await billimport.analyze(s, user, att.name or "", data, str(args.get("password") or ""))
    except billimport.BillImportError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, **{k: v for k, v in r.items() if k != "token"},
            "hint": "挑出没记过的（already=false）列给用户，问要不要加进固定支出、到期前提醒"}, None


EXECUTORS = {
    "bill_import": bill_import,
    "space_create": space_create,
    "space_update": space_update,
    "space_read": space_read,
    "budget_set": budget_set,
    "bill_save": bill_save,
    "bill_paid": bill_paid,
    "money_overview": money_overview,
    "share_list": share_list,
}
