"""工具注册表：每个工具属于哪一组、风险多大、多久超时、能不能和别的工具同时跑。

为什么分组：内置工具已经六十多个，每轮都把全部说明发给模型，一次要多花上万个 token，
工具一多模型也更容易挑错。所以每轮只带「常带着」的几组，其余按这句话里的关键词、
最近用过的组自动带上；还缺的，模型自己调 find_tools 拿出来（同一轮里立刻能用）。

风险（risk）从各模块的 READONLY / FREE / GATED 推出来，不用每个工具再写一遍：
- read：只看不改，可以同时跑几个（各自用独立的数据库会话）
- write：会改用户的数据，记进「做过的事」，大多能撤销
- confirm：必须先出确认卡片，用户点头才执行（发邮件、替你联系人、外部服务的改动）
"""

import re
import time
from dataclasses import dataclass, field

# ---------- 分组 ----------


@dataclass
class Group:
    id: str
    title: str
    desc: str
    feature: str
    tools: list[str]
    always: bool = False
    keywords: str = ""  # 用户这句话命中就自动带上这组
    titles: dict[str, str] = field(default_factory=dict)


GROUPS: list[Group] = [
    Group("core", "基础", "设提醒、记清单、改设置、确认卡片、后台任务", "core", [
        "create_reminder", "update_reminder", "cancel_reminder", "confirm_occurrence", "snooze_occurrence",
        "schedule_followup", "create_watch", "add_list_items", "set_list_items_due", "update_list_item", "merge_list_items", "check_list_items", "remove_list_items", "show_lists",
        "update_settings", "propose_actions", "decide_proposal", "start_task", "handoff",
    ], always=True, titles={
        "create_reminder": "设提醒", "update_reminder": "改提醒", "cancel_reminder": "取消提醒",
        "confirm_occurrence": "标记做完", "snooze_occurrence": "稍后再提醒", "schedule_followup": "约好回头问你",
        "create_watch": "帮你盯着", "add_list_items": "记到清单", "set_list_items_due": "改哪天做",
        "update_list_item": "改清单项", "merge_list_items": "合并重复任务", "check_list_items": "勾掉清单",
        "remove_list_items": "删清单项", "show_lists": "看清单", "update_settings": "改设置",
        "propose_actions": "出确认卡片", "decide_proposal": "按你的决定办", "start_task": "放到后台办",
        "handoff": "交给手机办（拨号、导航）",
    }),
    Group("memory", "记忆", "记住你说的、翻以前聊过的、按约定办事、学会做法", "memory", [
        "recall", "memory_add", "memory_forget", "memory_search", "conversation_search", "profile_update",
        "create_standing_intent", "cancel_standing_intent", "skill_save", "skill_view",
    ], always=True, titles={
        "recall": "回想（一次翻所有地方）",
        "memory_add": "记住", "memory_forget": "忘掉", "memory_search": "翻记忆", "conversation_search": "翻聊天记录",
        "profile_update": "更新对你的了解", "create_standing_intent": "记下约定", "cancel_standing_intent": "取消约定",
        "skill_save": "学会做法", "skill_view": "看做法",
    }),
    Group("web", "查资料", "联网搜索、读网页、查天气", "web", ["web_search", "read_webpage", "get_weather"], always=True,
          titles={"web_search": "搜索", "read_webpage": "读网页", "get_weather": "查天气"}),
    Group("browser", "看网页", "用浏览器打开要 JS 才显示的页面，点开、翻页、截图", "web", ["browse"],
          keywords=r"打开(这个)?(网页|网站|链接|页面)|浏览器|截(个)?图|点进去|官网|页面上",
          titles={"browse": "用浏览器看"}),
    Group("code", "算一算", "写段 Python 算数、分析表格、画图表、生成表格文件", "code", ["run_python"],
          keywords=r"算(一下|算|出)|计算|多少钱|利息|月供|房贷|汇率|统计|分析|表格|excel|xlsx|csv|图表|画(个|一张)?(图|表)|折线|柱状|饼图|平均|总和|百分比",
          titles={"run_python": "运行 Python"}),
    Group("money", "钱", "记账、预算、固定支出、月度花销", "money", [
        "add_expense", "delete_expense", "expense_summary", "budget_set", "bill_save", "bill_paid", "money_overview",
        "bill_import",
    ], keywords=r"花了|块钱|\d+\s*(块|元|rmb|¥)|¥|[^\d\s]\s*\d+(\.\d+)?\s*$|记账|账单|预算|开销|支出|消费|工资|房租|订阅|续费|还款|信用卡|报销|买了",
        titles={"add_expense": "记一笔", "delete_expense": "删一笔", "expense_summary": "算花销", "budget_set": "设预算",
                "bill_save": "记固定支出", "bill_paid": "标记已付", "money_overview": "看钱的情况",
                "bill_import": "导入账单找自动续费"}),
    Group("habits", "习惯和运动", "建习惯、打卡、看坚持得怎么样、微信运动步数", "habits",
          ["create_habit", "checkin_habit", "habit_stats", "steps_stats"],
          keywords=r"习惯|打卡|坚持|每天(都)?要|连续|步数|走了多少|运动|走路|跑步",
          titles={"create_habit": "建习惯", "checkin_habit": "打卡", "habit_stats": "看坚持情况", "steps_stats": "看步数"}),
    Group("journal", "日记", "把今天的事和心情记进日记、翻以前的日记", "memory", ["journal_save", "journal_read"],
          keywords=r"日记|心情|好累|累死|开心|难过|郁闷|心累|烦死|复盘|记一下今天|今天过得|今天还(行|好)",
          titles={"journal_save": "记日记", "journal_read": "翻日记"}),
    Group("topics", "关注的话题", "每天早上替你搜一遍关心的事，放进早报", "web", ["topic_follow", "topic_list", "topic_unfollow"],
          keywords=r"关注|订阅|每天(早上)?(告诉|跟)我|新闻|动态|资讯|留意",
          titles={"topic_follow": "关注话题", "topic_list": "看关注的话题", "topic_unfollow": "取消关注"}),
    Group("goals", "目标", "把大目标拆成步骤、记进展", "goals", ["create_goal", "update_goal", "goals_overview"],
          keywords=r"目标|计划|拆(成|一下)|步骤|进度|考(过|试)|备考|减肥|学会",
          titles={"create_goal": "定目标", "update_goal": "记进展", "goals_overview": "看目标"}),
    Group("docs", "文档", "写计划、清单、草稿，改文档", "docs", ["save_document", "update_document", "find_documents", "read_document"],
          keywords=r"文档|写(一份|个|篇)|草稿|方案|攻略|清单文档|总结一下|整理成|请假条|邮件草稿",
          titles={"save_document": "写文档", "update_document": "改文档", "find_documents": "找文档",
                  "read_document": "读文档"}),
    Group("saved", "收藏", "存链接和笔记，日后帮你翻出来", "saved", ["save_item", "search_saved", "read_saved"],
          keywords=r"收藏|存(一下|起来|下来)|稍后读|以后看|之前存的|我存过",
          titles={"save_item": "收藏", "search_saved": "翻收藏", "read_saved": "读收藏"}),
    Group("people", "人", "记住身边人的生日和喜好，帮家人设提醒", "people", ["person_save", "person_find", "create_invite"],
          keywords=r"妈|爸|老婆|老公|女朋友|男朋友|对象|孩子|儿子|女儿|朋友|同事|老板|生日|纪念日|喜欢什么|送(什么|礼)|帮(他|她|TA)",
          titles={"person_save": "记在 TA 名下", "person_find": "想想 TA", "create_invite": "帮家人设提醒"}),
    Group("mail", "邮箱", "找邮件、读邮件、存附件，你点头后替你发", "mail",
          ["email_search", "email_read", "email_attachment", "email_send"],
          keywords=r"邮件|邮箱|email|mail|发信|回信|收件",
          titles={"email_search": "找邮件", "email_read": "读邮件", "email_attachment": "存邮件附件", "email_send": "发邮件"}),
    Group("health", "健康", "记血压体重血糖、体检单抄指标和解读、记饮食估热量、吃药提醒（只记录和参考，不诊断）", "people",
          ["health_log", "lab_report_import", "meal_log", "medication_add", "medication_stop", "health_overview"],
          keywords=r"血压|体重|血糖|心率|睡眠|睡了|体温|发烧|公斤|斤|体检|化验|报告单|指标|吃了|早饭|午饭|晚饭|早餐|午餐|晚餐|热量|卡路里|吃药|药|健康",
          titles={"health_log": "记健康指标", "lab_report_import": "读体检单", "meal_log": "记饮食",
                  "medication_add": "记用药", "medication_stop": "停药", "health_overview": "看健康记录"}),
    Group("image", "做图", "按描述画一张图", "spaces", ["create_image"],
          keywords=r"画(一|个|张)|做(一)?张图|生成(一张)?图|头像|海报|配图|插画",
          titles={"create_image": "做图"}),
    Group("spaces", "专属页面", "给一件事搭一个页面：旅行、装修、备婚……", "spaces", ["space_create", "space_update", "space_read"],
          keywords=r"页面|看板|专属|旅行|装修|备婚|搬家|行程",
          titles={"space_create": "搭页面", "space_update": "改页面", "space_read": "看页面"}),
    Group("family", "家庭", "和家人共享清单", "family", ["share_list"],
          keywords=r"家人|家庭|共享|一起用|全家",
          titles={"share_list": "共享清单"}),
    Group("auto", "自动化", "「当……就……」：收到邮件、记了账、收藏了东西或到了时间，它在后台自己办", "auto",
          ["automation_create", "automation_list", "automation_update"],
          keywords=r"自动|每次|以后(收到|只要|一)|一(收到|有)|就(帮我|自动)|当.{1,20}(时|的时候)|规则",
          titles={"automation_create": "建自动化", "automation_list": "看自动化", "automation_update": "改自动化"}),
]

GROUP_BY_ID = {g.id: g for g in GROUPS}
GROUP_OF: dict[str, str] = {t: g.id for g in GROUPS for t in g.tools}
_KW = {g.id: re.compile(g.keywords, re.I) for g in GROUPS if g.keywords}

# ---------- 单个工具的运行参数 ----------

# 秒；没列出的 30 秒。None：不套外层超时——
# 代码和浏览器自己管时间（排队不算），确认卡片里要按顺序办好几件事，中途被掐断会出现「事办了、卡片还是待确认」
TIMEOUTS = {
    "web_search": 20, "read_webpage": 20, "get_weather": 15, "create_image": 150, "save_item": 60,
    "email_search": 50, "email_read": 40, "email_send": 40, "start_task": 10,
    "run_python": None, "browse": None, "decide_proposal": None,
    "lab_report_import": 180, "meal_log": 100, "email_attachment": 120, "bill_import": 60, "recall": 40,
}


def timeout_of(name: str) -> float | None:
    if name.startswith("mcp_"):
        return 35
    return TIMEOUTS.get(name, 30)


def risk_of(name: str) -> str:
    from . import mcp_tools, tools

    if mcp_tools.known(name):
        return "read" if mcp_tools.is_read_only(name) else "confirm"
    if name in tools.GATED:
        return "confirm"
    if name in tools.READONLY:
        return "read"
    return "write"


def parallel_ok(name: str) -> bool:
    """同一步里能和别的调用同时跑：只读、不改数据。"""
    return risk_of(name) == "read" and name != "find_tools"


# ---------- 外部内容之后的边界（runner.TurnGuard 用） ----------

# 结果里带着外人写的文字：网页、邮件、收藏的文章、外部服务的返回。
# 搜索摘要只有一两句，不算（不然「搜一下再帮我设提醒」也要先确认）；recall 只有翻到邮件、收藏、文件时才算
EXTERNAL = {
    "read_webpage", "browse", "email_search", "email_read", "email_attachment", "search_saved", "read_saved", "recall",
}
RECALL_EXTERNAL = {"email", "saved", "files"}
# 读过外部内容以后仍然可以直接办的改动：只是往用户自己的数据里加东西、看得见、能撤销，
# 而且不会变成以后每轮都带着的指令（记忆、画像、做法、约定、自动化这些不在里面）
SAFE_AFTER_EXTERNAL = {
    "create_reminder", "schedule_followup", "confirm_occurrence", "snooze_occurrence",
    "add_list_items", "set_list_items_due", "check_list_items",
    "add_expense", "bill_save", "save_item", "email_attachment",
    "save_document", "update_document", "create_goal", "update_goal",
    "create_habit", "checkin_habit", "journal_save", "meal_log", "health_log",
    "space_create", "space_update", "topic_follow", "create_image",
}
# 会按网址出去访问的工具：读过外部内容以后，只能去用户或读到的内容里出现过的网址
OUTBOUND = {"read_webpage", "browse"}


def is_external(name: str) -> bool:
    return name in EXTERNAL or name.startswith("mcp_")


def title_of(name: str) -> str:
    g = GROUP_BY_ID.get(GROUP_OF.get(name, ""))
    if g and name in g.titles:
        return g.titles[name]
    if name.startswith("mcp_"):
        from . import mcp_tools

        return f"{mcp_tools.server_of(name)} · {name.split('_', 2)[-1]}"
    return name


# ---------- 每轮带哪些组 ----------

_recent: dict[int, dict[str, float]] = {}  # user_id → {组: 最近一次用到的时间}；进程内，重启就忘，不要紧
STICKY_SECONDS = 6 * 3600


def touch(user_id: int, names) -> None:
    now = time.time()
    seen = _recent.setdefault(user_id, {})
    for n in names:
        g = GROUP_OF.get(n) or (f"mcp:{_mcp_server(n)}" if n.startswith("mcp_") else "")
        if g:
            seen[g] = now


def touch_groups(user_id: int, groups) -> None:
    now = time.time()
    seen = _recent.setdefault(user_id, {})
    for g in groups:
        seen[g] = now


def _mcp_server(name: str) -> str:
    from . import mcp_tools

    return mcp_tools.server_of(name)


def pick_groups(user_id: int, text: str, extra: list[str] | None = None) -> list[str]:
    """这一轮先带上的组：常带着的 + 话里提到的 + 6 小时内用过的 + 调用方指定的（如今晚问过复盘就带上日记）。"""
    picked = [g.id for g in GROUPS if g.always] + [g for g in (extra or []) if g in GROUP_BY_ID]
    for gid, rx in _KW.items():
        if gid not in picked and rx.search(text or ""):
            picked.append(gid)
    now = time.time()
    for gid, at in sorted((_recent.get(user_id) or {}).items(), key=lambda x: -x[1]):
        if now - at < STICKY_SECONDS and gid not in picked:
            picked.append(gid)
    return picked


def _all_defs() -> dict[str, dict]:
    from . import mcp_tools, tools

    out = {t["function"]["name"]: t for t in tools.TOOLS}
    for t in mcp_tools.defs():
        out[t["function"]["name"]] = t
    return out


def _available(gid: str) -> tuple[bool, str]:
    from . import browser, sandbox
    from ..config import get_settings
    from ..services import images

    if gid == "browser":
        return browser.available()
    if gid == "code":
        return sandbox.available()
    if gid == "image" and not images.available():
        return False, "服务端没配做图接口"
    if gid == "web" and not get_settings().search_provider:
        return True, "没配搜索服务，只能读网页和查天气"
    return True, ""


_GROUP_RANK = {g.id: i for i, g in enumerate(GROUPS)}


def _canonical_groups(groups: list[str]) -> list[str]:
    """按固定顺序排列工具组（内置组按 GROUPS 索引，MCP 组按字母序），避免 MRU 时间戳变动打断模型前缀缓存。"""
    uniq = list(dict.fromkeys(groups))
    return sorted(uniq, key=lambda gid: (0, _GROUP_RANK[gid]) if gid in _GROUP_RANK else (1, gid))


def defs_for(groups: list[str]) -> list[dict]:
    """这些组的工具说明（按规范稳定顺序排列以命中前缀缓存），加上 find_tools。"""
    from . import mcp_tools

    allx = _all_defs()
    out, seen = [], set()
    for gid in _canonical_groups(groups):
        if gid.startswith("mcp:"):
            server = gid[4:]
            names = [n for n in allx if n.startswith("mcp_") and mcp_tools.server_of(n) == server]
        else:
            g = GROUP_BY_ID.get(gid)
            if g is None or not _available(gid)[0]:
                continue
            names = g.tools
            if gid == "core":  # 新加了工具忘了归组：先跟着基础组走，免得用不上
                names = names + [n for n in allx if not n.startswith("mcp_") and n not in GROUP_OF]
        for n in names:
            if n in allx and n not in seen:
                seen.add(n)
                out.append(allx[n])
    return out + [FIND_TOOLS]


def group_ids() -> list[str]:
    from . import mcp_tools

    servers = sorted({mcp_tools.server_of(t["function"]["name"]) for t in mcp_tools.defs()})
    return [g.id for g in GROUPS] + [f"mcp:{s}" for s in servers if s]


def menu(loaded: list[str]) -> str:
    """系统提示里的「还没拿出来的能力」：一组一行。"""
    from . import mcp_tools

    lines = []
    for g in GROUPS:
        if g.id in loaded:
            continue
        ok, note = _available(g.id)
        if ok:
            lines.append(f"- {g.id}：{g.title}（{g.desc}）")
    for gid in group_ids():
        if gid.startswith("mcp:") and gid not in loaded:
            lines.append(f"- {gid}：外部服务 {gid[4:]}")
    if not lines:
        return ""
    _ = mcp_tools
    return ("下面这些能力这一轮还没拿出来。要用时先调 find_tools（groups 填组名），拿出来后同一轮就能用；"
            "不确定在哪组就填 query 描述要做的事：\n" + "\n".join(lines))


FIND_TOOLS = {
    "type": "function",
    "function": {
        "name": "find_tools",
        "description": "把还没拿出来的工具拿出来（系统提示「还没拿出来的能力」里列了组名）。拿出来后接着直接调用即可。",
        "parameters": {
            "type": "object",
            "properties": {
                "groups": {"type": "array", "items": {"type": "string"}, "description": "组名，如 money、code、browser"},
                "query": {"type": "string", "description": "不知道组名时，描述要做的事，如「画个柱状图」"},
            },
            "required": [],
        },
    },
}


def find(groups: list | None, query: str, loaded: list[str]) -> tuple[list[str], dict]:
    """find_tools 的执行：返回 (新拿出来的组, 给模型看的结果)。"""
    want = [str(g) for g in (groups or []) if isinstance(g, str)]
    q = (query or "").strip()
    if q:
        for g in GROUPS:
            if g.id in want:
                continue
            hay = g.title + g.desc + "".join(g.titles.values())
            if (g.keywords and _KW[g.id].search(q)) or any(w and w in hay for w in re.split(r"[\s，,、]+", q) if len(w) >= 2):
                want.append(g.id)
    valid = set(group_ids())
    new, missing = [], []
    for gid in want:
        if gid not in valid:
            missing.append(gid)
            continue
        ok, note = _available(gid) if not gid.startswith("mcp:") else (True, "")
        if not ok:
            missing.append(f"{gid}（{note}）")
            continue
        if gid not in loaded and gid not in new:
            new.append(gid)
    defs = {t["function"]["name"]: t for t in defs_for(new)}
    tools_list = [{"name": n, "what": (d["function"].get("description") or "")[:80]}
                  for n, d in defs.items() if n != "find_tools"]
    result = {"ok": bool(new) or not missing, "loaded": new, "tools": tools_list}
    if missing:
        result["not_found"] = missing
    if not new and not missing:
        result["note"] = "要的工具已经在手上了，直接调用"
    return new, result


# ---------- 「它会做的事」页 ----------


def catalog(used: dict[str, int]) -> list[dict]:
    from . import mcp_tools

    allx = _all_defs()
    out = []
    for g in GROUPS:
        ok, note = _available(g.id)
        out.append({
            "id": g.id, "title": g.title, "desc": g.desc, "feature": g.feature, "always": g.always,
            "available": ok, "note": note,
            "tools": [{"name": n, "title": title_of(n), "risk": risk_of(n), "used_7d": used.get(n, 0)}
                      for n in g.tools if n in allx],
        })
    servers: dict[str, list[str]] = {}
    for t in mcp_tools.defs():
        n = t["function"]["name"]
        servers.setdefault(mcp_tools.server_of(n), []).append(n)
    for server, names in sorted(servers.items()):
        out.append({
            "id": f"mcp:{server}", "title": server, "desc": "接入的外部服务", "feature": "web", "always": False,
            "available": True, "note": "",
            "tools": [{"name": n, "title": title_of(n), "risk": risk_of(n), "used_7d": used.get(n, 0)} for n in names],
        })
    return out
