"""预览用的示例数据（第十一批：它会做的事、自动化、分头查的后台任务）。

mock_extra.handle 最先问这里；返回 None 就交给后面的处理。
- GET /api/capabilities
- GET /api/automations、GET/PATCH/DELETE /api/automations/{id}
- GET /api/tasks/6（正在分头查）、/api/tasks/7（分头查完了）；导入时把这两件加进看板的任务列表
"""

import copy
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
STARTED = time.monotonic()


def _now():
    return datetime.now(TZ).replace(microsecond=0)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


# ======================================================================
# 它会做的事
# ======================================================================

def _t(name, title, risk, used=0):
    return {"name": name, "title": title, "risk": risk, "used_7d": used}


GROUPS = [
    {"id": "core", "title": "提醒和安排", "desc": "设提醒、改时间、到点追问、帮你盯着、放到后台办", "feature": "remind",
     "always": True, "available": True, "note": "", "tools": [
        _t("create_reminder", "设提醒", "write", 9), _t("update_reminder", "改提醒", "write", 2),
        _t("cancel_reminder", "取消提醒", "write"), _t("confirm_occurrence", "标记做完", "write", 4),
        _t("snooze_occurrence", "过会儿再提醒", "write", 1), _t("schedule_followup", "到时来问你", "write", 1),
        _t("create_watch", "帮你盯着", "write"), _t("start_task", "放到后台办", "write", 2),
        _t("propose_actions", "列出来等你点头", "read", 1), _t("decide_proposal", "按你的决定办", "write", 1),
        _t("update_settings", "改设置", "write")]},
    {"id": "memory", "title": "记忆和约定", "desc": "记住你说过的事、你的喜好，翻以前聊过的", "feature": "memory",
     "always": True, "available": True, "note": "", "tools": [
        _t("memory_add", "记住", "write", 3), _t("memory_search", "翻记忆", "read", 5),
        _t("conversation_search", "翻聊天记录", "read", 1), _t("memory_forget", "忘掉", "write"),
        _t("profile_update", "更新对你的了解", "write", 1), _t("create_standing_intent", "记下约定", "write"),
        _t("cancel_standing_intent", "取消约定", "write"), _t("skill_save", "学会一种做法", "write"),
        _t("skill_view", "看做法", "read")]},
    {"id": "web", "title": "查资料", "desc": "联网搜索、读网页、查天气", "feature": "web",
     "always": True, "available": True, "note": "", "tools": [
        _t("web_search", "搜索", "read", 21), _t("read_webpage", "读网页", "read", 5), _t("get_weather", "查天气", "read", 3)]},
    {"id": "lists", "title": "清单", "desc": "购物、待办、想看的，和家人共享", "feature": "lists",
     "always": True, "available": True, "note": "", "tools": [
        _t("add_list_items", "记到清单", "write", 4), _t("check_list_items", "勾掉", "write", 2),
        _t("remove_list_items", "删掉", "write"), _t("show_lists", "看清单", "read", 1), _t("share_list", "和家人共享", "write")]},
    {"id": "browser", "title": "用浏览器看", "desc": "打开要 JS 才显示的网页，点开、翻页、截图给你看", "feature": "web",
     "always": False, "available": True, "note": "", "tools": [_t("browse", "打开网页、点一点", "read", 2)]},
    {"id": "code", "title": "算一算", "desc": "写段 Python 算数、分析你发来的表格、画图", "feature": "code",
     "always": False, "available": True, "note": "", "tools": [_t("run_python", "写段代码跑一下", "read", 3)]},
    {"id": "money", "title": "钱", "desc": "记账、预算、固定支出、月度花销", "feature": "money",
     "always": False, "available": True, "note": "", "tools": [
        _t("add_expense", "记一笔", "write", 6), _t("delete_expense", "删一笔", "write"),
        _t("expense_summary", "算花了多少", "read", 2), _t("money_overview", "看钱的全貌", "read", 1),
        _t("budget_set", "设预算", "write"), _t("bill_save", "记固定支出", "write", 1), _t("bill_paid", "标记已付", "write")]},
    {"id": "people", "title": "人", "desc": "记住身边人的生日和喜好，替你约人", "feature": "people",
     "always": False, "available": True, "note": "", "tools": [
        _t("person_save", "记在 TA 名下", "write", 2), _t("person_find", "想想 TA", "read", 1),
        _t("create_invite", "帮家人设提醒", "confirm")]},
    {"id": "goals", "title": "目标和习惯", "desc": "把目标拆成步骤，习惯打卡", "feature": "goals",
     "always": False, "available": True, "note": "", "tools": [
        _t("create_goal", "定目标", "write"), _t("update_goal", "记进展", "write", 1), _t("goals_overview", "看目标", "read"),
        _t("create_habit", "建习惯", "write"), _t("checkin_habit", "打卡", "write", 3), _t("habit_stats", "看坚持得怎样", "read")]},
    {"id": "docs", "title": "文档", "desc": "写计划、清单、请假条，能改、能用 Word 发出去", "feature": "docs",
     "always": False, "available": True, "note": "", "tools": [
        _t("save_document", "写文档", "write", 1), _t("update_document", "改文档", "write"),
        _t("find_documents", "找文档", "read"), _t("read_document", "看文档", "read")]},
    {"id": "saved", "title": "收藏", "desc": "转发给它的文章、链接，记要点、打标签", "feature": "saved",
     "always": False, "available": True, "note": "", "tools": [
        _t("save_item", "收藏", "write", 2), _t("search_saved", "翻收藏", "read", 1), _t("read_saved", "看收藏", "read")]},
    {"id": "mail", "title": "邮箱", "desc": "找信、读信，你点头后替你回信", "feature": "mail",
     "always": False, "available": True, "note": "", "tools": [
        _t("email_search", "找信", "read", 2), _t("email_read", "读信", "read", 1), _t("email_send", "发信", "confirm")]},
    {"id": "spaces", "title": "专属页面", "desc": "给搬家、装修、旅行搭一页，随时往里加", "feature": "spaces",
     "always": False, "available": True, "note": "", "tools": [
        _t("space_create", "搭页面", "write"), _t("space_update", "改页面", "write", 1), _t("space_read", "看页面", "read")]},
    {"id": "automations", "title": "自动化", "desc": "「当……就……」，它在后台自己办", "feature": "auto",
     "always": False, "available": True, "note": "", "tools": [
        _t("automation_create", "建自动化", "write", 1), _t("automation_update", "开关、改、删", "write"),
        _t("automation_list", "看自动化", "read")]},
    {"id": "image", "title": "做图", "desc": "按你说的画一张图", "feature": "saved",
     "always": False, "available": False, "note": "服务端没配做图接口", "tools": [_t("create_image", "画图", "write")]},
    {"id": "mcp", "title": "外部服务", "desc": "接上的其他服务（MCP），比如你的笔记、日程", "feature": "core",
     "always": False, "available": False, "note": "还没接外部服务", "tools": []},
]


def _capabilities():
    tools = sum(len(g["tools"]) for g in GROUPS)
    always = sum(len(g["tools"]) for g in GROUPS if g["always"])
    return {
        "groups": GROUPS,
        "stats": {"tools": tools, "always": always, "calls_7d": 38, "ok_rate": 97, "top": [
            {"name": "web_search", "title": "搜索", "count": 21, "avg_ms": 1800},
            {"name": "create_reminder", "title": "设提醒", "count": 9, "avg_ms": 320},
            {"name": "add_expense", "title": "记一笔", "count": 6, "avg_ms": 210},
            {"name": "read_webpage", "title": "读网页", "count": 5, "avg_ms": 2600},
            {"name": "run_python", "title": "写段代码跑一下", "count": 3, "avg_ms": 1400},
        ]},
    }


# ======================================================================
# 自动化
# ======================================================================

def _ago(days=0, hour=9, minute=12):
    d = _now() - timedelta(days=days)
    return d.replace(hour=hour, minute=minute, second=0)


def _at_text(dt):
    days = (_now().date() - dt.date()).days
    hm = dt.strftime("%H:%M")
    if days == 0:
        return f"今天 {hm}"
    if days == 1:
        return f"昨天 {hm}"
    if days < 7:
        return f"{days} 天前 {hm}"
    return f"{dt.month}月{dt.day}日 {hm}"


def _run(rid, dt, status, trigger_text, summary, actions=()):
    return {"id": rid, "at": _iso(dt), "at_text": _at_text(dt), "status": status,
            "trigger_text": trigger_text, "summary": summary, "actions": list(actions)}


def _bill(name, amount, cycle, due):
    return {"type": "bill_saved", "bill": {"id": 31, "name": name, "amount": amount, "cycle_text": cycle,
                                           "next_due_text": due}}


def _rem(title, when):
    return {"type": "reminder_created", "reminder": {"id": 88, "title": title, "next_text": when}}


RUNS = {
    3: [
        _run(24, _ago(1, 9, 12), "done", "收到邮件：招商银行信用卡 11 月电子账单",
             "记下招行信用卡 3,241.5 元，12 月 8 日前还；7 日 20:00 提醒你",
             [_bill("招行信用卡", 3241.5, "每月", "12月8日"), _rem("还招行信用卡 3,241.5 元", "12月7日 20:00")]),
        _run(19, _ago(31, 9, 3), "done", "收到邮件：招商银行信用卡 10 月电子账单",
             "记下招行信用卡 2,876 元，11 月 8 日前还；7 日 20:00 提醒你",
             [_bill("招行信用卡", 2876, "每月", "11月8日"), _rem("还招行信用卡 2,876 元", "11月7日 20:00")]),
        _run(15, _ago(45, 14, 40), "skipped", "收到邮件：招商银行 积分到期提醒", "不是账单，没动"),
        _run(11, _ago(62, 9, 1), "done", "收到邮件：招商银行信用卡 9 月电子账单",
             "记下招行信用卡 1,964.2 元，10 月 8 日前还",
             [_bill("招行信用卡", 1964.2, "每月", "10月8日")]),
    ],
    4: [
        _run(23, _ago(2, 17, 0), "done", "每周五 17:00", "这周花了 1,236 元，比上周少 12%，餐饮占 45%"),
        _run(18, _ago(9, 17, 0), "done", "每周五 17:00", "这周花了 1,405 元，周末聚餐那顿占了 380 元"),
    ],
    5: [
        _run(21, _ago(3, 22, 18), "skipped", "收藏了：《小户型收纳的 12 个细节》", "标签是「收纳」，不带「装修」，没动"),
        _run(14, _ago(12, 21, 5), "done", "收藏了：《开放式厨房油烟怎么解决》",
             "把 3 条要点加进「新家装修」的灵感清单",
             [{"type": "space_updated", "space": {"id": 2, "title": "新家装修"}}]),
    ],
    6: [
        _run(22, _ago(0, 12, 41), "failed", "记了一笔：数码 1,299 元（AirPods）", "问你的消息没发出去：服务号窗口过期了，等你下次来时再问"),
    ],
}

AUTOMATIONS = [
    {"id": 3, "title": "招行账单来了就记下",
     "trigger": {"type": "email", "from": "招商银行", "subject": "账单"},
     "trigger_text": "收到「招商银行」发来、标题带「账单」的邮件",
     "action": "读出本期应还金额和最后还款日，记成固定支出，还款日前一天晚上 8 点提醒我",
     "tools": ["bill_save", "create_reminder"], "tools_text": ["记固定支出", "设提醒"],
     "enabled": True, "feature": "money", "next_text": "", "created_at": _iso(_ago(70))},
    {"id": 4, "title": "每周五总结这周花销",
     "trigger": {"type": "schedule", "repeat": {"freq": "weekly", "weekdays": [5], "time": "17:00"}},
     "trigger_text": "每周五 17:00",
     "action": "算这周花了多少、和上周比、哪类最多，一句话发给我",
     "tools": [], "tools_text": [],
     "enabled": True, "feature": "money", "next_text": "每周五 17:00", "created_at": _iso(_ago(20))},
    {"id": 5, "title": "装修文章归到专属页面",
     "trigger": {"type": "saved", "tag": "装修"},
     "trigger_text": "收藏了带「装修」标签的东西",
     "action": "挑出能用的要点，加进「新家装修」页面的灵感清单",
     "tools": ["space_update"], "tools_text": ["改专属页面"],
     "enabled": True, "feature": "spaces", "next_text": "", "created_at": _iso(_ago(15))},
    {"id": 6, "title": "大额支出问一句",
     "trigger": {"type": "expense", "min_amount": 500},
     "trigger_text": "记了一笔 500 元以上的支出",
     "action": "过一小时问我这笔花得值不值，回答记进这笔的备注",
     "tools": ["schedule_followup"], "tools_text": ["到时来问你"],
     "enabled": False, "feature": "remind", "next_text": "", "created_at": _iso(_ago(8))},
]

EXAMPLES = [
    {"title": "快递到了提醒我取", "trigger_text": "收到快递柜取件码短信转发的邮件",
     "action_text": "记下取件码，下班时提醒去取", "feature": "remind",
     "prompt": "以后收到快递取件码的邮件，就记下取件码，下班 18:30 提醒我去取"},
    {"title": "大额支出记原因", "trigger_text": "记了一笔 1000 元以上的支出",
     "action_text": "问一句花在哪，记进备注", "feature": "money",
     "prompt": "以后我记了 1000 元以上的支出，过一会儿问我花在哪了，把原因记进备注"},
    {"title": "每月 1 号复盘", "trigger_text": "每月 1 号 9:00",
     "action_text": "上个月的钱、习惯、目标做成一页回顾", "feature": "goals",
     "prompt": "每月 1 号早上 9 点，帮我把上个月的花销、习惯和目标进展做个复盘发给我"},
]


def _out(a):
    runs = RUNS.get(a["id"], [])
    last = runs[0] if runs else None
    out = copy.deepcopy(a)
    out["runs"] = len(runs)
    out["last_run"] = ({"at_text": last["at_text"], "status": last["status"], "summary": last["summary"]}
                       if last else None)
    return out


def _find(aid):
    return next((a for a in AUTOMATIONS if a["id"] == aid), None)


def _automations(method, path, body):
    if path == "/api/automations" and method == "GET":
        return {"items": [_out(a) for a in AUTOMATIONS], "examples": EXAMPLES}
    m = re.fullmatch(r"/api/automations/(\d+)", path)
    if not m:
        return None
    a = _find(int(m.group(1)))
    if a is None:
        return None  # 交给 serve.py 回 404
    if method == "GET":
        return {"automation": _out(a), "runs": RUNS.get(a["id"], [])}
    if method == "PATCH":
        body = body or {}
        if isinstance(body.get("enabled"), bool):
            a["enabled"] = body["enabled"]
        if isinstance(body.get("title"), str) and body["title"].strip():
            a["title"] = body["title"].strip()[:40]
        return _out(a)
    if method == "DELETE":
        AUTOMATIONS.remove(a)
        return {"ok": True}
    return None


# ======================================================================
# 分头查的后台任务
# ======================================================================

def _src(title, url, site):
    return {"title": title, "url": url, "site": site}


# (kind, label, detail, branch)
_SEAT_STEPS = [
    ("plan", "拆成 4 条线分头查：价格、碰撞测试、口碑、安装", "", None),
    ("search", "搜索：好孩子 CS700 宝得适 百变骑士 价格", "找到 6 条", 1),
    ("search", "搜索：ADAC 2025 儿童安全座椅 测试 成绩", "找到 5 条", 2),
    ("browse", "用浏览器看：京东 好孩子 CS700 商品页", "点开了「优惠」，截了一屏", 1),
    ("search", "搜索：小红书 安全座椅 真实测评 避坑", "找到 8 条", 3),
    ("code", "算到手价：叠满减、券和国补", "三款到手价 1,899 / 2,299 / 3,180 元", 1),
    ("read", "读网页：ADAC Kindersitze-Test Herbst 2025", "adac.de", 2),
    ("read", "读网页：什么值得买 安全座椅 晒单 120 篇汇总", "smzdm.com", 3),
]
_SEAT_SOURCES = [
    _src("好孩子 CS700 京东自营", "https://item.jd.com/100012345.html", "jd.com"),
    _src("ADAC Kindersitze-Test Herbst 2025", "https://www.adac.de/kindersitze-test", "adac.de"),
    _src("安全座椅真实晒单 120 篇汇总", "https://www.smzdm.com/p/98765/", "smzdm.com"),
]

_VAC_STEPS = [
    ("plan", "拆成 3 条线分头查：参数和价格、真实口碑、你家的户型", "", None),
    ("search", "搜索：3000 元 扫地机器人 2025 推荐 参数", "找到 6 条", 1),
    ("search", "搜索：石头 P10 追觅 S20 科沃斯 T30 口碑 缺点", "找到 7 条", 2),
    ("think", "翻记忆：你家 89 平、两只猫、木地板", "", 3),
    ("browse", "用浏览器看：京东 三款对比页", "看了参数表，截了一屏", 1),
    ("code", "算三款的每平米清扫时间和耗材年花费", "耗材一年 260 / 310 / 420 元", 1),
    ("read", "读网页：猫毛家庭扫地机 3 个月使用体验", "zhihu.com", 2),
    ("read", "读网页：木地板拖地湿度怎么调", "jd.com", 3),
    ("think", "对一对：吸猫毛、木地板、预算", "", None),
    ("write", "整理成对比和推荐", "", None),
]
_VAC_SOURCES = [
    _src("三款扫地机参数对比（京东）", "https://www.jd.com/compare/123", "jd.com"),
    _src("养猫家庭扫地机 3 个月体验", "https://www.zhihu.com/question/55555", "zhihu.com"),
    _src("扫地机器人耗材价格汇总 2025", "https://www.smzdm.com/p/66666/", "smzdm.com"),
]
VAC_RESULT = """## 结论：选石头 P10

预算 3000 内、两只猫、木地板，**石头 P10（2,799 元）** 最合适。

## 为什么
- **吸猫毛**：滚刷是橡胶的，猫毛不缠，三个月体验帖里差评最少
- **木地板**：拖地湿度三档可调，最低档不会泡地板
- **耗材**：一年大约 260 元，三款里最省

## 另外两款
1. 追觅 S20（2,999 元）：拖地更干净，但毛发缠刷的反馈多
2. 科沃斯 T30（2,699 元）：便宜，耗材一年 420 元，算下来不划算
"""


def _steps(defs, start, gap):
    return [{"at": _iso(start + timedelta(seconds=i * gap)), "kind": k, "label": label, "detail": detail, "branch": b}
            for i, (k, label, detail, b) in enumerate(defs)]


def _seat_task():
    now = _now()
    start = now - timedelta(seconds=len(_SEAT_STEPS) * 14 + 6)
    return {
        "id": 6, "goal": "比较三款儿童安全座椅：价格、碰撞测试、口碑", "status": "running",
        "progress": "第 8 步：读网页：什么值得买", "result": "", "doc_id": None,
        "created_at": _iso(start), "finished_at": None,
        "elapsed_text": f"{(now - start).seconds // 60} 分 {(now - start).seconds % 60} 秒",
        "plan": {"branches": [
            {"id": 1, "title": "价格：京东、天猫三款的到手价", "status": "done", "steps_count": 3,
             "summary": "到手价 1,899 / 2,299 / 3,180 元"},
            {"id": 2, "title": "碰撞测试：ADAC 和 C-NCAP 成绩", "status": "running", "steps_count": 2, "summary": ""},
            {"id": 3, "title": "口碑：小红书、什么值得买的真实反馈", "status": "running", "steps_count": 2, "summary": ""},
            {"id": 4, "title": "安装：ISOFIX 和你的车型适不适配", "status": "queued", "steps_count": 0, "summary": ""},
        ]},
        "steps": _steps(_SEAT_STEPS, start, 14),
        "sources": _SEAT_SOURCES,
    }


def _vac_task():
    start = _now() - timedelta(hours=2, minutes=10)
    return {
        "id": 7, "goal": "帮我挑一台 3000 元内的扫地机器人，家里有两只猫", "status": "done",
        "progress": "", "result": VAC_RESULT, "doc_id": None,
        "created_at": _iso(start), "finished_at": _iso(start + timedelta(minutes=3, seconds=12)),
        "elapsed_text": "3 分 12 秒",
        "plan": {"branches": [
            {"id": 1, "title": "参数和价格", "status": "done", "steps_count": 3, "summary": "三款都在 2,700–3,000 元，石头耗材最省"},
            {"id": 2, "title": "真实口碑，尤其是猫毛", "status": "done", "steps_count": 2, "summary": "石头橡胶滚刷不缠毛，追觅缠毛反馈多"},
            {"id": 3, "title": "对上你家：89 平、木地板", "status": "failed", "steps_count": 2, "summary": "没查到 T30 的木地板实测，按参数估的"},
        ]},
        "steps": _steps(_VAC_STEPS, start, 19),
        "sources": _VAC_SOURCES,
    }


TASK_FNS = {6: _seat_task, 7: _vac_task}
_GONE = set()


def _register_tasks():
    """把这两件加进看板的任务列表（serve.py 作为主程序时）。"""
    try:
        import __main__
        tasks = getattr(__main__, "TASKS", None)
    except Exception:  # noqa: BLE001
        return
    if not isinstance(tasks, list):
        return
    have = {t.get("id") for t in tasks}
    for tid, fn in TASK_FNS.items():
        if tid not in have:
            t = fn()
            tasks.append({k: t[k] for k in ("id", "goal", "status", "progress", "result", "created_at",
                                             "finished_at", "doc_id")})


_register_tasks()


def _tasks(method, path):
    m = re.fullmatch(r"/api/tasks/(\d+)", path)
    if not m:
        return None
    tid = int(m.group(1))
    if tid not in TASK_FNS or tid in _GONE:
        return None
    if method == "GET":
        return TASK_FNS[tid]()
    if method == "DELETE":
        _GONE.add(tid)  # 让 mock_extra / serve.py 接着把它从看板删掉
    return None


# ======================================================================

def handle(method, path, query, body):
    if path == "/api/capabilities" and method == "GET":
        return _capabilities()
    out = _automations(method, path, body)
    if out is not None:
        return out
    return _tasks(method, path)
