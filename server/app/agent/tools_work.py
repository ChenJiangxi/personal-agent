"""第三批工具：目标和计划、文档。由 tools.py 在末尾导入并注册。

执行函数签名同 tools.py：(s, user, args) -> (给模型的结果, 给前端的 action)。
"""

from ..services import docs, goals
from .tools import ToolError, _fn

_STEP = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "具体、能勾掉的一步，如「报名 12 月 N2 考试」"},
        "due": {"type": "string", "description": "这一步的截止日期 YYYY-MM-DD，可省略"},
    },
    "required": ["title"],
}

TOOLS = [
    _fn(
        "create_goal",
        "用户说出一个要花几周到几个月、需要分几步才能达成的目标（考证、减重、存钱、学技能、搬家、准备婚礼）时，"
        "拆成 3-7 个具体、能勾掉的步骤记下来，之后跟踪进度。单件小事用提醒或清单，不要建目标。",
        {
            "title": {"type": "string", "description": "目标，一句话，如「年底前考过 N2」"},
            "why": {"type": "string", "description": "用户说过的原因，没说就省略"},
            "target_date": {"type": "string", "description": "目标日期 YYYY-MM-DD，没有就省略"},
            "steps": {"type": "array", "items": _STEP, "description": "按先后排列；能估出日期的步骤带上 due"},
            "checkin_days": {"type": "integer", "minimum": 0, "maximum": 30,
                             "description": "几天没进展就主动来问一次，默认 7；用户说别问就 0"},
        },
        ["title", "steps"],
    ),
    _fn(
        "update_goal",
        "记录目标的进展：勾掉做完的步骤、加步骤、删步骤、改日期，或把整个目标标为完成 / 放弃。"
        "用户说「词汇背完了」这类话时，对照下面「用户的目标」里的步骤 id 勾掉。",
        {
            "goal_id": {"type": "integer"},
            "done_steps": {"type": "array", "items": {"type": "integer"}, "description": "做完的步骤 id"},
            "undone_steps": {"type": "array", "items": {"type": "integer"}, "description": "勾错了要取消的步骤 id"},
            "add_steps": {"type": "array", "items": _STEP},
            "remove_steps": {"type": "array", "items": {"type": "integer"}},
            "status": {"type": "string", "enum": ["active", "done", "dropped"]},
            "note": {"type": "string", "description": "这次进展的一句话说明，如「语法第 3 单元有点吃力」"},
            "target_date": {"type": "string", "description": "新的目标日期 YYYY-MM-DD"},
            "title": {"type": "string"},
        },
        ["goal_id"],
    ),
    _fn("goals_overview", "看用户所有目标（含已完成、已放弃）和每一步的状态。", {
        "include_finished": {"type": "boolean", "description": "是否包括已完成和放弃的，默认 false"},
    }, []),
    _fn(
        "save_document",
        "把替用户写好的东西存成一份文档：请假条、邮件、通知、会议纪要、行程、攻略、清单式方案、调研结果。"
        "用户之后能在小程序里打开、复制，或导出成 Word 转发。存好后聊天里只说一两句概要，不要把全文再贴一遍。",
        {
            "title": {"type": "string", "description": "标题，让人一眼知道是什么，如「请假条（12月3日下午）」"},
            "content": {"type": "string", "description": "完整正文。可用简单 Markdown：# 标题、- 列表、1. 编号、**加粗**、空行分段"},
            "kind": {"type": "string", "enum": list(docs.KINDS), "description":
                     "letter 信件邮件通知 | note 纪要笔记 | plan 计划行程 | report 调研结果 | form 表格 | other"},
        },
        ["title", "content"],
    ),
    _fn(
        "update_document",
        "修改已有文档：用户说「语气再正式点」「加上联系方式」「把第二段删了」时，给出改好后的完整正文；只是补一段就用 append。",
        {
            "doc_id": {"type": "integer"},
            "content": {"type": "string", "description": "改好后的完整正文"},
            "append": {"type": "string", "description": "接在末尾的新内容"},
            "title": {"type": "string"},
        },
        ["doc_id"],
    ),
    _fn("find_documents", "按关键词找用户的文档（标题和正文），不给关键词就列最近的。", {
        "query": {"type": "string"},
    }, []),
    _fn("read_document", "读一份文档的完整正文，修改或引用之前先读。", {"doc_id": {"type": "integer"}}, ["doc_id"]),
]

READONLY = {"goals_overview", "find_documents", "read_document"}


def _ids(v) -> list[int]:
    out = []
    for x in v or []:
        try:
            out.append(int(str(x).lstrip("sS")))
        except ValueError:
            continue
    return out


async def create_goal(s, user, args):
    try:
        g = await goals.create(s, user, args.get("title", ""), why=args.get("why") or "",
                               target_date=args.get("target_date"), steps=args.get("steps") or [],
                               checkin_days=args.get("checkin_days", 7))
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = await goals.goal_out(s, user, g)
    if not out["total"]:
        raise ToolError("至少要拆出一步")
    return {"ok": True, "goal": out,
            "hint": "目标已记下。回复里用一两句说拆成了几步、第一步是什么，再问要不要给关键步骤设提醒"}, {
        "type": "goal_created", "goal": out}


async def update_goal(s, user, args):
    from sqlalchemy import select

    from ..models import GoalStep

    try:
        g = await goals.get_own(s, user, args.get("goal_id"))
    except LookupError as e:
        raise ToolError(str(e)) from None
    steps = {st.id: st for st in (await s.execute(select(GoalStep).where(GoalStep.goal_id == g.id))).scalars()}
    done_titles = []
    try:
        for sid in _ids(args.get("done_steps")):
            if sid in steps and goals.set_step_done(g, steps[sid], True):
                done_titles.append(steps[sid].title)
        for sid in _ids(args.get("undone_steps")):
            if sid in steps:
                goals.set_step_done(g, steps[sid], False)
        for sid in _ids(args.get("remove_steps")):
            if sid in steps:
                await s.delete(steps.pop(sid))
                goals.touch(g)
        for st in args.get("add_steps") or []:
            if isinstance(st, dict):
                await goals.add_step(s, user, g, st.get("title", ""), st.get("due"))
        if args.get("title"):
            g.title = str(args["title"]).strip()[:100] or g.title
        if args.get("target_date"):
            g.target_date = goals.parse_day(args["target_date"])
        if args.get("note"):
            g.note = str(args["note"]).strip()[:500]
            goals.touch(g, progressed=True)
        status_changed = goals.set_status(g, args["status"]) if args.get("status") else False
    except ValueError as e:
        raise ToolError(str(e)) from None
    goals.touch(g)
    await s.flush()
    out = await goals.goal_out(s, user, g)
    hint = ""
    if out["total"] and out["done"] == out["total"] and g.status == "active":
        hint = "所有步骤都勾完了，问一句目标是不是达成了，是的话 status=done"
    return {"ok": True, "goal": out, "hint": hint}, {
        "type": "goal_updated", "goal": out, "done": done_titles, "status_changed": status_changed}


async def goals_overview(s, user, args):
    rows = await goals.list_goals(s, user, "all" if args.get("include_finished") else "active")
    return {"ok": True, "goals": [await goals.goal_out(s, user, g) for g in rows]}, None


async def save_document(s, user, args):
    try:
        d = await docs.create(s, user, args.get("title", ""), args.get("content", ""), args.get("kind") or "other")
    except ValueError as e:
        raise ToolError(str(e)) from None
    out = docs.doc_out(d, user.timezone)
    return {"ok": True, "doc": out,
            "hint": "已存成文档，用户能在小程序里打开、复制或导出 Word。回复里一两句说写了什么、哪里可能要他补充"}, {
        "type": "doc_saved", "doc": out, "updated": False}


async def update_document(s, user, args):
    try:
        d = await docs.get_own(s, user, args.get("doc_id"))
        previous = {"title": d.title, "content": d.content}
        if not any(args.get(k) for k in ("content", "append", "title")):
            raise ValueError("要给出 content、append 或 title")
        docs.update(d, title=args.get("title") or None, content=args.get("content") or None,
                    append=args.get("append") or None)
    except (LookupError, ValueError) as e:
        raise ToolError(str(e)) from None
    await s.flush()
    out = docs.doc_out(d, user.timezone)
    return {"ok": True, "doc": out}, {"type": "doc_saved", "doc": out, "updated": True, "_previous": previous}


async def find_documents(s, user, args):
    rows = await docs.search(s, user, args.get("query") or "", limit=10)
    return {"ok": True, "docs": [docs.doc_out(d, user.timezone) for d in rows]}, None


async def read_document(s, user, args):
    try:
        d = await docs.get_own(s, user, args.get("doc_id"))
    except LookupError as e:
        raise ToolError(str(e)) from None
    out = docs.doc_out(d, user.timezone, with_content=True)
    if len(out["content"]) > 8000:
        out["content"] = out["content"][:8000] + "…（太长，后面省略）"
    return {"ok": True, "doc": out}, None


EXECUTORS = {
    "create_goal": create_goal,
    "update_goal": update_goal,
    "goals_overview": goals_overview,
    "save_document": save_document,
    "update_document": update_document,
    "find_documents": find_documents,
    "read_document": read_document,
}
