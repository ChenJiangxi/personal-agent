"""第四批工具：分层记忆、检索、事件约定、技能、后台任务。由 tools.py 在末尾导入注册。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Memory, StandingIntent, Task, User
from ..services import intents, memory, skills, tasks
from ..timeutil import human_time, local_to_utc, parse_local
from .tools import ToolError, _fn

TOOLS = [
    _fn(
        "profile_update",
        "改画像（每轮都会给你看的那两段）。directives 写用户希望你怎么做事（如「提醒要提前说具体时间」「晚上 11 点后别打扰」），"
        "core 写长期不变的事实（住哪、工作、家人、作息、健康状况）。按行操作；超出上限会报错并返回当前内容，先合并旧的再写。",
        {
            "section": {"type": "string", "enum": ["directives", "core"]},
            "operations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "op": {"type": "string", "enum": ["add", "replace", "remove"]},
                        "old": {"type": "string", "description": "replace/remove 时：要改的那一行里的一段原文"},
                        "text": {"type": "string", "description": "add/replace 时：新的一行，一句完整的话"},
                    },
                    "required": ["op"],
                },
            },
        },
        ["section", "operations"],
    ),
    _fn(
        "memory_add",
        "记一条记忆（不常驻提示，需要时按相关度找回来）。偏好、计划、发生过的事、零碎事实放这里；最核心、天天用得上的放画像。"
        "情况变了（换了口味、搬了家、换了工作）就直接记新的，旧的会自动标成「不再成立」，不用删。",
        {
            "kind": {"type": "string", "enum": ["fact", "preference", "event", "plan"]},
            "content": {"type": "string", "description": "一句完整的话，带上人名；说到时间一律写成具体日期（「下周三」按现在换算成 2026-12-16），"
                                                         "如「2026-11-30 和王总吃饭，他不喝酒」"},
            "since": {"type": "string", "description": "这件事从哪天开始成立，YYYY-MM-DD（「上周搬到深圳」「这个月起改喝拿铁」）；不知道就不填"},
            "importance": {"type": "integer", "minimum": 1, "maximum": 10,
                           "description": "过敏、忌口、慢性病、在吃的药、安全相关的给 9–10（8 以上每轮都带着，不靠检索）；一般的事 5"},
            "valid_until": {"type": "string", "description": "计划、临时状况什么时候过期，YYYY-MM-DD HH:MM，可空"},
            "quote": {"type": "string", "description": "依据的原话，从用户说的话里摘一句（40 字以内），用户能看到这条记忆是从哪来的"},
            "about": {
                "type": "object",
                "description": "只和某件事或某个人有关时填（如只关于「搬家」这个专属页面、「考 N2」这个目标、「妈妈」），聊到那件事时才优先想起",
                "properties": {"type": {"type": "string", "enum": ["space", "goal", "person"]}, "name": {"type": "string"}},
                "required": ["type", "name"],
            },
        },
        ["kind", "content"],
    ),
    _fn("memory_forget", "删掉一条记忆。只在用户明确让你忘掉、或者它本来就记错了时用；情况变了（换口味、搬家、换工作）不要删，"
        "直接 memory_add 记新的，旧的会自动标成「不再成立」，以后还能回答「以前怎样」。",
        {"memory_id": {"type": "integer", "description": "即 [m5] 里的 5"}}, ["memory_id"]),
    _fn("memory_search", "按意思找记忆。下面「相关记忆」里没有、但你觉得应该记过的时候用。"
        "query 写几种说法、用空格隔开（如「妈妈 母亲 工作 职业」）；一条都没对上时会给你最重要的几十条，自己看有没有意思相关的。",
        {"query": {"type": "string"}, "kind": {"type": "string", "enum": ["fact", "preference", "event", "plan"]},
         "past": {"type": "boolean", "description": "true：只找以前成立、现在已经不成立的（用户问「以前」「原来」「什么时候变的」）"}},
        ["query"]),
    _fn("conversation_search", "翻以前的聊天记录（用户问「上次说的那个」「我之前跟你说过」时用）。",
        {"query": {"type": "string"}}, ["query"]),
    _fn(
        "create_standing_intent",
        "记下一个事件约定：以后用户说到某些词时提醒你某件事。如「下次我提到王总，提醒我他不喝酒」。",
        {
            "triggers": {"type": "array", "items": {"type": "string"}, "description": "触发词，如 [\"王总\"]"},
            "note": {"type": "string", "description": "触发时要提醒的内容"},
            "days": {"type": "integer", "minimum": 1, "maximum": 365, "description": "有效期，默认 90 天"},
        },
        ["triggers", "note"],
    ),
    _fn("cancel_standing_intent", "取消一个事件约定（只在用户明确说不用了时）。",
        {"intent_id": {"type": "integer"}}, ["intent_id"]),
    _fn("skill_view", "加载一个技能的完整做法（下面「技能」里列了名字），做对应的事之前先看。",
        {"name": {"type": "string"}}, ["name"]),
    _fn(
        "skill_save",
        "把一套用户反复用的多步流程存成技能，下次照着做。只在同样的流程出现第二次、或用户说「以后都这样」时用。",
        {
            "name": {"type": "string", "description": "8 字以内"},
            "description": {"type": "string", "description": "一句话：什么时候用"},
            "body": {"type": "string", "description": "编号步骤，写清用哪些工具、注意什么"},
        },
        ["name", "description", "body"],
    ),
    _fn(
        "start_task",
        "把要多步查资料、比较、整理的事放到后台做（如「研究一下东京 12 月的天气、穿衣和三天行程」「比较这三款空气净化器」）。"
        "做完会推送结果。简单问题直接回答，别开后台任务。",
        {"goal": {"type": "string", "description": "要办成什么，写清范围和要的结果形式"}},
        ["goal"],
    ),
]

TOOLS.append(_fn(
    "recall",
    "一句话同时翻用户的记忆、聊天记录、收藏、文档、日记、身边的人、发来过的图片和文件（连了邮箱再翻邮件），按相关度合在一起给你，"
    "每条带来源和时间。用户问「我上次说的那家店」「妈妈的体检报告放哪了」「之前存过的那篇装修文章」这类回想的事，先用它。",
    {
        "query": {"type": "string"},
        "sources": {"type": "array", "items": {"type": "string",
                    "enum": ["memory", "chat", "saved", "docs", "journal", "people", "files", "email"]},
                    "description": "只翻哪些，不填就全翻"},
    },
    ["query"],
))

READONLY = {"memory_search", "conversation_search", "skill_view", "recall"}
# 后台回顾可用的工具
REVIEW = {"profile_update", "memory_add", "memory_forget", "memory_search", "skill_save", "skill_view"}


CRISIS_NOT_KEPT = ("说到轻生、自伤的话不记成长期记忆：当时已经按危机回应处理过；记下来会每轮都带进提示，"
                   "也是敏感信息。别的内容照常记。")


def _crisis_text(*texts) -> bool:
    """2026-12-11 本机多轮自测：后台回顾把「小林说不想活了」存成重要度 9 的记忆，会每轮都带着。代码里直接拦。"""
    from . import crisis

    return any(crisis.SIGNAL.search(str(t or "")) for t in texts)


async def profile_update(s: AsyncSession, user: User, args):
    section = args.get("section")
    if _crisis_text(*[o.get("text") for o in args.get("operations") or [] if isinstance(o, dict)]):
        raise ToolError(CRISIS_NOT_KEPT)
    p = await memory.get_profile(s, user)
    before = getattr(p, section, "") if section in memory.CAPS else ""
    try:
        p = await memory.update_profile(s, user, section, operations=args.get("operations") or [])
    except memory.CapExceeded as e:
        raise ToolError(f"{e}。当前内容如下，先合并或删掉旧的再写：\n{e.current}") from None
    except ValueError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, "section": section, "length": len(getattr(p, section))}, {
        "type": "profile_updated", "section": section, "previous": before}


async def memory_add(s, user, args):
    if _crisis_text(args.get("content")):
        raise ToolError(CRISIS_NOT_KEPT)
    valid_until = None
    if args.get("valid_until"):
        try:
            valid_until = local_to_utc(parse_local(args["valid_until"]), user.timezone)
        except ValueError as e:
            raise ToolError(str(e)) from None
    valid_from = None
    if args.get("since"):
        try:
            valid_from = local_to_utc(parse_local(str(args["since"])[:10] + " 00:00"), user.timezone)
        except ValueError:
            valid_from = None  # 日期写坏了不影响记下来
    scope = await memory.resolve_scope(s, user, args.get("about"))
    try:
        m, created = await memory.add(s, user, args.get("kind") or "fact", args.get("content") or "",
                                      args.get("importance") or 5, valid_until,
                                      source_text=(str(args["quote"])[:120] if args.get("quote") else None), scope=scope,
                                      valid_from=valid_from)
    except ValueError as e:
        raise ToolError(str(e)) from None
    res = await memory.resolve(s, user, m) if created else {"duplicate_of": None, "invalidated": []}
    if res["duplicate_of"]:
        return {"ok": True, "memory_id": res["duplicate_of"], "already_known": True}, None
    action = {"type": "memory_saved", "memory": memory.memory_out(m, user.timezone)} if created else None
    out = {"ok": True, "memory_id": m.id, "already_known": not created}
    if res["invalidated"]:
        out["replaced"] = res["invalidated"]  # 旧说法已标成不再成立
    return out, action


async def memory_forget(s, user, args):
    from .tools import parse_id

    mid = parse_id(args.get("memory_id"), "m")
    m = await s.get(Memory, mid) if mid is not None else None
    if m is None or m.user_id != user.id:
        raise ToolError("找不到这条记忆")
    out = memory.memory_out(m, user.timezone)
    from ..models import ProductEvent

    await s.delete(m)
    s.add(ProductEvent(user_id=user.id, kind="memory_forgotten"))  # 只记忘了一条，不记内容
    await s.flush()
    return {"ok": True}, {"type": "memory_forgotten", "memory": out}


async def memory_search(s, user, args):
    past = bool(args.get("past"))
    hits = await memory.search(s, user, args.get("query") or "", k=8, kind=args.get("kind"), min_score=0.05, past=past)
    tz = user.timezone
    out = {"ok": True, "past": past, "results": [
        {"id": m.id, "kind": m.kind, "content": m.content,
         **({"until": human_time(m.invalid_at, tz)} if m.invalid_at else {})} for m, _ in hits]}
    if not hits:
        # 字面和检索词都没对上：把最重要、最近的几十条一行一条给模型，让它自己按意思判断（每条截 60 字，约一千多 token）
        cond = (Memory.status == "superseded") & Memory.invalid_at.is_not(None) if past else (Memory.status == "active")
        q = select(Memory).where(Memory.user_id == user.id, cond)
        if args.get("kind"):
            q = q.where(Memory.kind == args["kind"])
        rows = (await s.execute(q.order_by(Memory.importance.desc(), Memory.observed_at.desc()).limit(40))).scalars().all()
        if rows:
            out["no_match"] = "没有直接对上的。下面是最重要的几十条，自己看有没有意思相关的；都不相关就是没记过，别编"
            out["browse"] = [{"id": m.id, "content": m.content[:60]} for m in rows]
    return out, None


async def conversation_search(s, user, args):
    return {"ok": True, "results": await memory.search_messages(s, user, args.get("query") or "")}, None


async def create_standing_intent(s, user, args):
    try:
        i = await intents.create(s, user, args.get("triggers") or [], args.get("note") or "", int(args.get("days") or 90))
    except ValueError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, "intent_id": i.id}, {"type": "intent_created", "intent": intents.intent_out(i, user.timezone)}


async def cancel_standing_intent(s, user, args):
    from .tools import parse_id

    iid = parse_id(args.get("intent_id"), "i")
    i = await s.get(StandingIntent, iid) if iid is not None else None
    if i is None or i.user_id != user.id:
        raise ToolError("找不到这个约定")
    i.state = "cancelled"
    await s.flush()
    return {"ok": True}, None


async def skill_view(s, user, args):
    try:
        body = await skills.view(s, user, args.get("name") or "")
    except ValueError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, "name": args.get("name"), "steps": body}, None


async def skill_save(s, user, args):
    try:
        r = await skills.save(s, user, args.get("name") or "", args.get("description") or "", args.get("body") or "")
    except ValueError as e:
        raise ToolError(str(e)) from None
    return {"ok": True}, {"type": "skill_saved", "skill": {"name": r.name, "description": r.description,
                                                            "builtin": False, "use_count": r.use_count}}


async def start_task(s, user, args):
    from sqlalchemy import func, select

    running = (
        await s.execute(
            select(func.count()).select_from(Task).where(Task.user_id == user.id, Task.status.in_(("queued", "running")))
        )
    ).scalar_one()
    if running >= 3:
        raise ToolError("后台已经有 3 件事在办，等办完一件再加")
    try:
        t = await tasks.create(s, user, args.get("goal") or "")
    except ValueError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, "task_id": t.id, "hint": "告诉用户已经放到后台，办完会推给他"}, {
        "type": "task_started", "task": tasks.task_out(t, user.timezone)}


async def recall(s, user, args):
    from ..services import recall as recall_svc

    hits = await recall_svc.recall(s, user, args.get("query") or "", args.get("sources"))
    # 记忆的「用到」在 memory.search 里按相关度门槛记过了，这里不重复算
    return {"ok": True, "results": hits, "hint": "" if hits else "哪里都没翻到，直说没找到，别编"}, None


EXECUTORS = {
    "recall": recall,
    "profile_update": profile_update,
    "memory_add": memory_add,
    "memory_forget": memory_forget,
    "memory_search": memory_search,
    "conversation_search": conversation_search,
    "create_standing_intent": create_standing_intent,
    "cancel_standing_intent": cancel_standing_intent,
    "skill_view": skill_view,
    "skill_save": skill_save,
    "start_task": start_task,
}
