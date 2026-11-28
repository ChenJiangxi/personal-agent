"""小程序浏览器预览：一个返回示例数据的假后端 + 静态文件服务。

    python3 tools/mp-preview/serve.py
    打开 http://127.0.0.1:8765/?page=pages/chat/index

只依赖 Python 标准库。数据是写死的示例，接口形状按 docs/api.md。
网址参数：page=页面路径；send=打开聊天页后自动发送的一句话；其他参数原样传给页面（如 id=88）。
"""

import json
import mimetypes
import re
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, unquote
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
MP_ROOT = (HERE.parent.parent / "miniprogram").resolve()
WEB = HERE / "web"
PORT = 8765

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime.now(TZ).replace(second=0, microsecond=0)


def at(days=0, hh=None, mm=0):
    d = NOW + timedelta(days=days)
    if hh is not None:
        d = d.replace(hour=hh, minute=mm)
    return d.isoformat(timespec="seconds")


def later_today(minutes):
    """今天还没到的一个时刻。离午夜不够时按比例往后排（最长按 160 分钟算），保证「今天接下来」有东西且时间各不相同"""
    left = (NOW.replace(hour=23, minute=59) - NOW).total_seconds() / 60
    m = minutes if left >= 160 else max(1, int(left * minutes / 160))
    d = NOW + timedelta(minutes=m)
    if m >= 10:
        d = d.replace(minute=d.minute - d.minute % 5)
    return d.isoformat(timespec="seconds")


def next_weekday(hh, mm, weekdays):
    for i in range(0, 15):
        c = (NOW + timedelta(days=i)).replace(hour=hh, minute=mm)
        if c.isoweekday() in weekdays and c > NOW:
            return c.isoformat(timespec="seconds")
    return NOW.isoformat()


USER = {"id": 1, "has_oa": True, "timezone": "Asia/Shanghai", "nag_interval_min": 10, "nag_max": 2, "credits": 2,
        "city": "上海", "followups": True, "weekly_preview": False,
        "agent_name": "小盯", "agent_style": "gentle", "avatar": "persimmon", "onboarded": True,
        "proactive": True, "quiet_start": "23:00", "quiet_end": "08:00"}
# PATCH /api/me 会改这些；首次设置页可以直接打开 ?page=pages/onboarding/index 看
CONFIG = {"agent_name": "小盯", "oa_name": "小盯助理", "reminder_template_id": "tmpl_preview"}

OCCURRENCES = {
    88: {"id": 88, "reminder_id": 13, "title": "交房租", "note": "转给房东 3200", "content": "",
         "scheduled_at": at(0, 20, 0), "status": "sent", "nag_count": 1, "confirmed_at": None},
    80: {"id": 80, "reminder_id": 12, "title": "上班打卡", "note": "", "content": "",
         "scheduled_at": at(0, 8, 55), "status": "confirmed", "nag_count": 0, "confirmed_at": at(0, 8, 58)},
    79: {"id": 79, "reminder_id": 15, "title": "今日安排", "note": "",
         "content": "早。今天两件事：08:55 上班打卡，20:00 交房租（3200 转给房东）。周三下午别忘了接女儿。",
         "scheduled_at": at(0, 8, 0), "status": "done", "nag_count": 0, "confirmed_at": None},
    75: {"id": 75, "reminder_id": 17, "title": "吃维生素", "note": "", "content": "",
         "scheduled_at": at(-1, 21, 0), "status": "missed", "nag_count": 2, "confirmed_at": None},
}

# 消息带的附件。url 里的 {host} 在返回时换成请求的地址
ATTACHMENTS = {
    20: [{"id": 1, "kind": "file", "name": "家长会通知.pdf", "size": 182044, "url": ""}],
    26: [{"id": 3, "kind": "file", "name": "家长会通知.pdf", "size": 204800, "url": ""}],
    22: [{"id": 2, "kind": "file", "name": "体检预约单.pdf", "size": 96512, "url": ""}],
}

INVITE_MOM = {"token": "inv-mom", "title": "吃降压药", "rule_text": "每天 08:00", "note": "",
              "for_label": "妈妈", "from_label": "儿子", "status": "accepted", "mine": True,
              "last_status": "今天 08:12 已确认"}
INVITES = {
    "inv-mom": INVITE_MOM,
    "inv-dad": {"token": "inv-dad", "title": "复查血压", "rule_text": "12月10日 09:00", "note": "带上次的化验单",
                "for_label": "爸爸", "from_label": "儿子", "status": "pending", "mine": True, "last_status": None},
    # 别人发给当前用户的：打开 ?page=pages/invite/index&token=inv-for-me 看接受页
    "inv-for-me": {"token": "inv-for-me", "title": "晚上 10 点前睡觉", "rule_text": "每天 22:00",
                   "note": "别熬夜了", "for_label": "爸爸", "from_label": "女儿", "status": "pending",
                   "mine": False, "last_status": None},
}

TOKYO_RESULT = (
    "天气：12 月下旬东京多晴，白天 9–13°C，早晚 3–5°C，基本不下雨，比上海干。\n"
    "穿衣：薄羽绒或厚大衣 + 毛衣，围巾手套带上；室内暖气足，里面别穿太厚。\n"
    "行程（3 天）：\n"
    "第 1 天：浅草寺、隅田川散步，傍晚上晴空塔看夜景。\n"
    "第 2 天：上野公园和博物馆，下午去秋叶原，晚上新宿。\n"
    "第 3 天：明治神宫、表参道，下午涩谷，晚上银座买东西。\n"
    "小提示：12/29 起很多店开始年末休息，购物尽量排在前两天；圣诞前后热门餐厅要提前约。\n"
    "来源：日本气象厅往年 12 月数据、东京观光官网、两篇游记（链接在后台记录里）。"
)
TASKS = [
    {"id": 4, "goal": "整理东京 12 月下旬的天气、穿衣和三天行程", "status": "done", "progress": "",
     "result": TOKYO_RESULT, "created_at": at(0, 20, 50), "finished_at": at(0, 21, 10), "doc_id": 104},
    {"id": 5, "goal": "比较一下上海到东京 12/20 的航班，直飞、晚上回来的", "status": "running",
     "progress": "查了 3 个网页", "result": "", "created_at": at(0, 21, 30), "finished_at": None, "doc_id": None},
]


# ---------- 目标和文档（第六批） ----------

WEEK_CN = "一二三四五六日"


def ymd(days):
    return (NOW + timedelta(days=days)).strftime("%Y-%m-%d")


def due_text(d):
    if not d:
        return ""
    dt = datetime.strptime(d, "%Y-%m-%d")
    return f"{dt.month}月{dt.day}日（周{WEEK_CN[dt.weekday()]}）"


def _step(sid, title, due=None, done_at=None):
    return {"id": sid, "title": title, "due": due, "done": bool(done_at), "done_at": done_at}


GOALS = [
    {"id": 3, "title": "12 月考过 N2", "why": "明年想申请东京的工作，简历上要写 N2", "target_date": ymd(8),
     "status": "active", "checkin_days": 7, "note": "词汇背到第 1200 个，语法第 3 单元有点吃力",
     "created_at": at(-20, 21, 0), "updated_at": at(0, 21, 20), "finished_at": None,
     "steps": [_step(13, "报名、打印准考证", ymd(-10), at(0, 21, 20)),
               _step(15, "听力每天 20 分钟，坚持到考前", None, at(-3, 22, 0)),
               _step(11, "背完 N2 核心词汇 2000 个", ymd(-1)),
               _step(12, "语法书过一遍（15 个单元）", ymd(3)),
               _step(14, "做两套真题，严格计时", ymd(6)),
               _step(16, "考前一天：准备证件和文具，查好考场路线", ymd(7))]},
    {"id": 4, "title": "年底前存够 3 万应急金", "why": "", "target_date": f"{NOW.year}-12-31",
     "status": "active", "checkin_days": 14, "note": "",
     "created_at": at(-1, 22, 30), "updated_at": at(-1, 22, 30), "finished_at": None,
     "steps": [_step(21, "工资到账当天先转 5000 到余额宝", None, at(-1, 22, 40)),
               _step(22, "停掉两个不用的视频会员", ymd(2)),
               _step(23, "记一个月账，看看哪里能省", ymd(25)),
               _step(24, "年终奖到账再转 8000", ymd(30))]},
    {"id": 2, "title": "体重减到 65 公斤", "why": "体检说血脂偏高", "target_date": ymd(-20),
     "status": "done", "checkin_days": 7, "note": "65.2，差不多了",
     "created_at": at(-90, 20, 0), "updated_at": at(-18, 8, 0), "finished_at": at(-18, 8, 0),
     "steps": [_step(31, "晚饭主食减半", None, at(-80, 20, 0)),
               _step(32, "每周跑 3 次，每次 5 公里", None, at(-40, 20, 0)),
               _step(33, "戒掉含糖饮料", None, at(-30, 20, 0))]},
]


def goal_out(g, with_steps=True):
    today = NOW.strftime("%Y-%m-%d")
    steps = [dict(st, due_text=due_text(st["due"]), overdue=bool(st["due"] and not st["done"] and st["due"] < today))
             for st in g["steps"]]
    nxt = next((st for st in steps if not st["done"]), None)
    out = {k: v for k, v in g.items() if k != "steps"}
    out.update(done=sum(1 for st in steps if st["done"]), total=len(steps), next_step=nxt)
    if with_steps:
        out["steps"] = steps
    return out


def _goal(gid):
    return next((g for g in GOALS if g["id"] == gid), None)


KIND_TEXT = {"letter": "信件", "note": "笔记", "plan": "计划", "report": "调研", "form": "表格", "other": "文档"}

DOCS = [
    {"id": 101, "title": "请假条（12月3日下午）", "kind": "letter", "source": "chat",
     "created_at": at(0, 21, 25), "updated_at": at(0, 21, 25),
     "content": "王经理：\n\n您好！我女儿学校 12 月 3 日（周三）下午 14:00 召开家长会，需要家长到场。"
                "特申请当天下午请假半天（13:30–18:00），手头的周报会在当天上午完成并发给小林。\n\n"
                "请批准，谢谢！\n\n张明\n12 月 1 日"},
    {"id": 102, "title": "周会纪要 · 11 月 27 日", "kind": "note", "source": "chat",
     "created_at": at(-1, 11, 0), "updated_at": at(-1, 11, 5),
     "content": "# 周会纪要\n\n**时间**：11 月 27 日 10:00–10:40\n**参加**：王经理、小林、我\n\n"
                "## 结论\n- 新版首页 12 月 10 日上线，**不再加需求**\n- 埋点方案由小林周五前给出\n\n"
                "## 待办\n1. 我：周三前把设计稿终稿发群里\n2. 小林：周五前给埋点方案\n3. 王经理：确认上线公告的时间\n\n"
                "---\n\n下次周会：12 月 4 日 10:00"},
    {"id": 103, "title": "搬家清单", "kind": "plan", "source": "chat",
     "created_at": at(-4, 22, 0), "updated_at": at(-2, 21, 30),
     "content": "## 搬家前一周\n- 联系搬家公司，确认 12 月 14 日上午 9 点\n- 网上办宽带迁移\n"
                "- 不穿的衣服捐掉或挂闲鱼\n\n## 搬家当天\n1. 抄水电燃气表，拍照留底\n2. 证件和贵重物品自己带\n"
                "3. 新家先开窗通风"},
    {"id": 104, "title": "东京 12 月下旬：天气、穿衣和三天行程", "kind": "report", "source": "task",
     "created_at": at(0, 21, 10), "updated_at": at(0, 21, 10),
     "content": "## 天气\n12 月下旬东京多晴，白天 9–13°C，早晚 3–5°C，基本不下雨，比上海干。\n\n"
                "## 穿衣\n- 薄羽绒或厚大衣 + 毛衣\n- 围巾手套带上\n- 室内暖气足，里面别穿太厚\n\n"
                "## 行程（3 天）\n1. **第 1 天**：浅草寺、隅田川散步，傍晚上晴空塔看夜景\n"
                "2. **第 2 天**：上野公园和博物馆，下午秋叶原，晚上新宿\n"
                "3. **第 3 天**：明治神宫、表参道，下午涩谷，晚上银座\n\n"
                "## 小提示\n12/29 起很多店开始年末休息，购物尽量排在前两天；圣诞前后热门餐厅要提前约。\n\n"
                "来源：日本气象厅往年 12 月数据、东京观光官网、两篇游记。"},
]


def _plain(text):
    t = re.sub(r"^#{1,3}\s+|^[-*]\s+|^\d+[.、]\s*", "", text, flags=re.M).replace("**", "")
    return re.sub(r"\s+", " ", t.replace("---", "")).strip()


def doc_out(d, with_content=False):
    out = {k: v for k, v in d.items() if k != "content"}
    plain = _plain(d["content"])
    out.update(kind_text=KIND_TEXT.get(d["kind"], "文档"), preview=plain[:80],
               words=len(re.sub(r"\s", "", plain)))
    if with_content:
        out["content"] = d["content"]
    return out


def _doc(did):
    return next((d for d in DOCS if d["id"] == did), None)

INTENTS = [
    {"id": 2, "triggers": ["王总"], "note": "提到王总时提醒：他喜欢喝茶，别送酒", "fires": 1, "max_fires": 3,
     "state": "armed", "expires_at": at(80, 0, 0)},
    {"id": 3, "triggers": ["体检", "医院"], "note": "说到体检就提醒：对芒果过敏、去年血脂偏高，记得跟医生说",
     "fires": 0, "max_fires": 3, "state": "armed", "expires_at": at(60, 0, 0)},
    {"id": 1, "triggers": ["装修"], "note": "提到装修时提醒：找老李要那家木工的电话", "fires": 3, "max_fires": 3,
     "state": "done", "expires_at": at(30, 0, 0)},
]

SKILLS = [
    {"name": "交房租流程", "description": "每月 28 号前转账 3200 给房东，截图发房东并记账", "builtin": False,
     "use_count": 3, "last_used_at": at(-1, 20, 5)},
    {"name": "周五周报", "description": "周五 17:00 收集本周完成的事和下周计划，按固定格式整理", "builtin": False,
     "use_count": 2, "last_used_at": at(-2, 17, 0)},
    {"name": "出差准备", "description": "出差前一天的清单：证件、充电器、发票抬头，提醒订车", "builtin": True,
     "use_count": 1, "last_used_at": at(-12, 21, 0)},
    {"name": "看病就医", "description": "挂号、要带的东西、问医生的问题清单，事后来问结果", "builtin": True,
     "use_count": 0, "last_used_at": None},
    {"name": "每周复盘", "description": "周日晚上回顾这周的提醒完成情况和下周安排", "builtin": True,
     "use_count": 4, "last_used_at": at(-6, 21, 0)},
]

PROFILE = {
    "directives": "提醒要提前说具体时间，不说「待会儿」；\n别在晚上 11 点后打扰，早上 8 点前也别发；\n回复简短，能一句说完就一句。",
    "core": "在上海工作，工作日 9 点上班，8:55 前要打卡；\n女儿上小学二年级，周三 16:30 放学；\n对芒果过敏；每月 28 号给房东交房租 3200 元。",
    "updated_at": at(0, 3, 0),
}
PROFILE_LIMITS = {"directives": 1500, "core": 2000}

# Message.actions（和流式 action 事件同形），让聊天记录重新加载后卡片还在
ACTIONS = {
    25: [{"type": "invite_created", "invite": INVITE_MOM}],
    27: [{"type": "proposal_created", "proposal_id": 5}],
    29: [{"type": "task_started", "task": dict(TASKS[0], status="running", progress="", result="", finished_at=None)}],
    30: [{"type": "task_done", "task": TASKS[0]}],
    36: [{"type": "goal_created", "goal_id": 4}],
    32: [{"type": "goal_updated", "goal_id": 3, "done": ["报名、打印准考证"], "status_changed": False}],
    34: [{"type": "doc_saved", "doc_id": 101, "updated": False}],
}

# (id, role, text, channel, 天偏移, 时, 分, occurrence_id)
MESSAGES = [
    (20, "user", "", "mp", -1, 21, 30, None),
    (21, "assistant", "看到了：下周四 19:00 开家长会，在三楼礼堂。已经设好下周四 18:30 提醒你出门。", "mp", -1, 21, 30, None),
    (22, "user", "这个帮我看看", "mp", -1, 21, 40, None),
    (23, "assistant", "体检约在 12月5日 09:30，要空腹、带身份证。提醒设好了，前一晚 21:00 我再提醒你别吃东西。", "mp", -1, 21, 40, None),
    (1, "user", "工作日早上 8:55 提醒我上班打卡", "oa", -1, 22, 10, None),
    (2, "assistant", "设好了：工作日（周一到周五）08:55 提醒你打卡，没确认我会追问。", "oa", -1, 22, 10, None),
    (35, "user", "帮我定个目标：年底前存够 3 万应急金", "mp", -1, 22, 30, None),
    (36, "assistant", "好，拆成了 4 步，每两周我来问一次进展。第一步今天就能做：工资到账先转 5000，要我每月 10 号提醒你吗？", "mp", -1, 22, 30, None),
    (3, "assistant", OCCURRENCES[79]["content"], "push", 0, 8, 0, 79),
    (4, "assistant", "⏰ 上班打卡\n\n做完回我一句「好了」，或点这里确认", "push", 0, 8, 55, 80),
    (5, "user", "好了", "oa", 0, 8, 58, None),
    (6, "assistant", "收到，今天的打卡记上了。", "oa", 0, 8, 58, None),
    (7, "user", "我女儿每周三下午四点半放学，每周三提醒我去接她", "mp", 0, 19, 2, None),
    (8, "assistant", "记住了，你女儿每周三 16:30 放学。\n已设：每周三 16:00 提醒你出门接她，提前半小时，够吗？", "mp", 0, 19, 2, None),
    (9, "user", "够。另外每天早上 8 点给我列一下今天要做的事", "mp", 0, 19, 5, None),
    (10, "assistant", "好，每天 08:00 我把当天的提醒整理成一条发给你。", "mp", 0, 19, 5, None),
    (11, "assistant", "⏰ 交房租\n转给房东 3200\n\n做完回我一句「好了」，或点这里确认", "push", 0, 20, 0, 88),
    (12, "assistant", "「交房租」还没确认，做完了吗？回我一句就行，或点这里确认", "push", 0, 20, 10, 88),
    (24, "user", "提醒我妈每天早上 8 点吃降压药", "mp", 0, 20, 20, None),
    (25, "assistant", "好，卡片在下面，点「发给妈妈」转给她，她点一下就生效。之后她确认了或者忘了，我都告诉你。", "mp", 0, 20, 20, None),
    (26, "user", "这个帮我看看", "mp", 0, 20, 40, None),
    (27, "assistant", "是学校发的家长会通知。我找到三件事，你看要我办哪些：", "mp", 0, 20, 40, None),
    (28, "user", "帮我研究一下 12 月下旬去东京：天气、穿什么，再排个三天行程", "mp", 0, 20, 50, None),
    (29, "assistant", "好，这件事放到后台慢慢查，办好了告诉你。", "mp", 0, 20, 50, None),
    (30, "assistant", "东京的事整理好了，结果在下面。", "push", 0, 21, 10, None),
    (31, "user", "N2 准考证打印好了，词汇背到 1200 了", "mp", 0, 21, 20, None),
    (32, "assistant", "记上了。词汇比计划晚了一天，这周末补 800 个来得及，要我周六早上提醒你吗？", "mp", 0, 21, 20, None),
    (33, "user", "帮我写个请假条，12月3日下午去开家长会", "mp", 0, 21, 25, None),
    (34, "assistant", "写好了，你看下，要改哪里直接说。", "mp", 0, 21, 25, None),
]

USAGE = {"calls": 37, "limit": 400}  # 今天调了几次模型 / 每天上限

PROPOSALS = {
    5: {"id": 5, "summary": "从家长会通知里找到这些，要我办吗？",
        "items": [{"index": 0, "label": "设提醒：12月3日（周三）14:00 家长会"},
                  {"index": 1, "label": "前一天 20:00 提醒你签好回执"},
                  {"index": 2, "label": "记进待办：带回执单"}],
        "status": "pending", "results": [], "decided_at": None},
}
_PROPOSAL_RESULTS = {0: "已设提醒 · 12月3日 14:00", 1: "已设提醒 · 12月2日 20:00", 2: "已记进待办"}


def proposal_actions(indexes):
    """确认后真正执行的结果（和聊天流里的 action 事件同形）"""
    out = []
    if 0 in indexes:
        out.append({"type": "reminder_created", "reminder": {
            "id": 41, "title": "家长会", "note": "三楼礼堂", "kind": "notify", "at": at(5, 14, 0), "repeat": None,
            "repeat_text": "", "next_fire_at": at(5, 14, 0), "require_confirm": True, "status": "active",
            "from_label": None, "watch": None}})
    if 1 in indexes:
        out.append({"type": "reminder_created", "reminder": {
            "id": 42, "title": "签家长会回执", "note": "", "kind": "notify", "at": at(4, 20, 0), "repeat": None,
            "repeat_text": "", "next_fire_at": at(4, 20, 0), "require_confirm": True, "status": "active",
            "from_label": None, "watch": None}})
    if 2 in indexes:
        out.append({"type": "list_changed", "list": "待办", "added": ["带回执单"], "done": [], "removed": []})
    return out


def decide_proposal(pid, approve, indexes=None):
    p = PROPOSALS[pid]
    if p["status"] != "pending":
        return p, []
    now = datetime.now(TZ).isoformat(timespec="seconds")
    if not approve:
        p.update(status="rejected", decided_at=now)
        return p, []
    idx = sorted(set(indexes if indexes is not None else [i["index"] for i in p["items"]]))
    p.update(status="approved", decided_at=now,
             results=[{"index": i, "ok": True, "label": _PROPOSAL_RESULTS.get(i, "办好了")} for i in idx])
    for i in idx:
        ACTIVITIES.insert(0, {"id": _new_id("activity"), "kind": "proposal_item",
                              "label": _PROPOSAL_RESULTS.get(i, "办好了") + "（家长会通知）",
                              "created_at": now, "undoable": True, "undone": False})
    actions = proposal_actions(idx)
    for a in actions:
        r = a.get("reminder")
        if r and all(x["id"] != r["id"] for x in REMINDERS):
            REMINDERS.append(dict(r))
    return p, actions


WATCHES = [
    {"id": 31, "title": "上海→东京 12/20 机票", "note": "", "kind": "watch", "at": None,
     "repeat": {"freq": "hourly", "time": "09:00", "every": 6, "weekdays": None, "day": None},
     "repeat_text": "每 6 小时", "next_fire_at": at(0, 23, 0), "require_confirm": False, "status": "active",
     "from_label": None,
     "watch": {"check": "上海飞东京 12 月 20 日的最低价，降到 1500 以下告诉我", "last_status": "上海→东京 12/20 最低 ¥1,860",
               "checked_at": at(0, 15, 0), "stop_after_notify": True, "ends_at": at(21, 0, 0)}},
    {"id": 32, "title": "学校通知", "note": "", "kind": "watch", "at": None,
     "repeat": {"freq": "hourly", "time": "08:00", "every": 3, "weekdays": None, "day": None},
     "repeat_text": "每 3 小时", "next_fire_at": at(0, 23, 0), "require_confirm": False, "status": "active",
     "from_label": None,
     "watch": {"check": "学校公众号有没有发停课、放假或家长会的新通知", "last_status": None,
               "checked_at": None, "stop_after_notify": False, "ends_at": None}},
]

ACTIVITIES = []


def msg_out(m, host):
    mid, role, text, ch, d, hh, mm, occ = m
    atts = [dict(a, url=a["url"].replace("{host}", host)) for a in ATTACHMENTS.get(mid, [])]
    actions = []
    for a in ACTIONS.get(mid, []):
        if a.get("type") == "proposal_created":
            # 确认卡片总是带当前状态
            actions.append({"type": "proposal_created", "proposal": PROPOSALS[a["proposal_id"]]})
        elif "goal_id" in a:
            g = _goal(a["goal_id"])
            if g:
                actions.append(dict({k: v for k, v in a.items() if k != "goal_id"}, goal=goal_out(g)))
        elif "doc_id" in a:
            doc = _doc(a["doc_id"])
            if doc:
                actions.append(dict({k: v for k, v in a.items() if k != "doc_id"}, doc=doc_out(doc)))
        else:
            actions.append(a)
    return {"id": mid, "role": role, "text": text, "channel": ch, "created_at": at(d, hh, mm),
            "occurrence": OCCURRENCES.get(occ) if occ else None, "attachments": atts, "actions": actions}


REMINDERS = [
    {"id": 12, "title": "上班打卡", "note": "", "kind": "notify", "at": None,
     "repeat": {"freq": "weekly", "time": "08:55", "weekdays": [1, 2, 3, 4, 5], "day": None},
     "repeat_text": "工作日 08:55", "next_fire_at": next_weekday(8, 55, {1, 2, 3, 4, 5}),
     "require_confirm": True, "status": "active"},
    {"id": 15, "title": "今日安排", "note": "", "kind": "agent", "at": None,
     "repeat": {"freq": "daily", "time": "08:00", "weekdays": None, "day": None},
     "repeat_text": "每天 08:00", "next_fire_at": at(1, 8, 0), "require_confirm": False, "status": "active"},
    {"id": 14, "title": "接女儿放学", "note": "16:30 放学", "kind": "notify", "at": None,
     "repeat": {"freq": "weekly", "time": "16:00", "weekdays": [3], "day": None},
     "repeat_text": "每周三 16:00", "next_fire_at": next_weekday(16, 0, {3}), "require_confirm": True,
     "status": "active"},
    {"id": 18, "title": "给妈妈打电话", "note": "", "kind": "notify", "at": at(1, 19, 0), "repeat": None,
     "repeat_text": "", "next_fire_at": at(1, 19, 0), "require_confirm": True, "status": "active"},
    {"id": 16, "title": "体检", "note": "空腹，带身份证", "kind": "notify", "at": at(7, 9, 30), "repeat": None,
     "repeat_text": "", "next_fire_at": at(7, 9, 30), "require_confirm": True, "status": "active"},
    {"id": 20, "title": "面试结果", "note": "周三下午的二面", "kind": "followup", "at": next_weekday(20, 0, {3}),
     "repeat": None, "repeat_text": "", "next_fire_at": next_weekday(20, 0, {3}), "require_confirm": False,
     "status": "active"},
    {"id": 21, "title": "喝水", "note": "", "kind": "notify", "at": None,
     "repeat": {"freq": "daily", "time": "15:00", "weekdays": None, "day": None},
     "repeat_text": "每天 15:00", "next_fire_at": at(1, 15, 0), "require_confirm": False, "status": "active",
     "from_label": "老婆"},
    {"id": 23, "title": "取快递", "note": "菜鸟驿站，取件码 6-2-3018", "kind": "notify", "at": later_today(70),
     "repeat": None, "repeat_text": "", "next_fire_at": later_today(70), "require_confirm": True, "status": "active"},
    {"id": 24, "title": "把方案发给小林", "note": "", "kind": "followup", "at": later_today(150), "repeat": None,
     "repeat_text": "", "next_fire_at": later_today(150), "require_confirm": False, "status": "active"},
    {"id": 22, "title": "跑步", "note": "", "kind": "habit", "at": None,
     "repeat": {"freq": "daily", "time": "07:00", "weekdays": None, "day": None},
     "repeat_text": "每天 07:00", "next_fire_at": at(1, 7, 0), "require_confirm": True, "status": "active"},
]
for _r in REMINDERS:
    _r.setdefault("from_label", None)

LIST_ITEMS = [
    {"id": 1, "list": "购物", "content": "牛奶", "done": False, "created_at": at(0, 9, 10), "done_at": None},
    {"id": 2, "list": "购物", "content": "鸡蛋", "done": False, "created_at": at(0, 9, 10), "done_at": None},
    {"id": 3, "list": "购物", "content": "洗衣液", "done": False, "created_at": at(-1, 20, 0), "done_at": None},
    {"id": 4, "list": "购物", "content": "五号电池", "done": True, "created_at": at(-2, 18, 0), "done_at": at(-1, 12, 0)},
    {"id": 5, "list": "想看", "content": "《漫长的季节》", "done": False, "created_at": at(-4, 22, 0), "done_at": None},
    {"id": 6, "list": "想看", "content": "《沙丘 2》", "done": False, "created_at": at(-6, 22, 0), "done_at": None},
    {"id": 7, "list": "想看", "content": "《奥本海默》", "done": True, "created_at": at(-9, 22, 0), "done_at": at(-3, 23, 0)},
]


def _month_days():
    """本月已过的每一天（最多 28 天），给示例账目用"""
    return [d for d in range(0, min(NOW.day, 28))]


EXPENSES = []
_samples = [("餐饮", 32.5, "午饭"), ("交通", 45, "打车"), ("餐饮", 18, "咖啡"), ("购物", 199, "运动鞋打折"),
            ("日用", 56.8, "洗衣液和纸巾"), ("娱乐", 88, "电影两张"), ("医疗", 36, "感冒药"), ("餐饮", 126, "和同事晚饭"),
            ("交通", 6, "地铁"), ("餐饮", 24, "早饭")]
for _i, _back in enumerate(_month_days()[::-1][:len(_samples)]):
    _cat, _amt, _note = _samples[_i]
    EXPENSES.append({"id": _i + 1, "amount": _amt, "category": _cat, "note": _note,
                     "spent_at": at(-_back, 12 + _i % 8, 15)})

HABITS = [
    {"id": 1, "name": "跑步", "remind_time": "07:00", "streak": 5, "total": 23, "done_today": False,
     "last7": [False, True, True, True, True, True, False]},
    {"id": 2, "name": "读书 20 分钟", "remind_time": None, "streak": 12, "total": 40, "done_today": True,
     "last7": [True, True, True, True, True, True, True]},
    {"id": 3, "name": "不喝含糖饮料", "remind_time": "21:00", "streak": 0, "total": 9, "done_today": False,
     "last7": [True, False, True, True, False, False, False]},
]
_next_id = {"item": 100, "expense": 100, "habit": 100, "att": 100, "activity": 100, "proposal": 100,
            "step": 100, "goal": 100, "doc": 200}


def _new_id(kind):
    _next_id[kind] += 1
    return _next_id[kind]


ACTIVITIES.extend([
    {"id": 60, "kind": "invite_created", "label": "帮你给妈妈设提醒：每天 08:00 吃降压药（等她接受）",
     "created_at": at(0, 20, 20), "undoable": True, "undone": False},
    {"id": 59, "kind": "reminder_created", "label": "设了提醒：明天 19:00 给妈妈打电话",
     "created_at": at(0, 19, 40), "undoable": True, "undone": False},
    {"id": 58, "kind": "habit_checked", "label": "跑步打卡，连续 5 天", "created_at": at(0, 7, 20),
     "undoable": False, "undone": False},
    {"id": 57, "kind": "memory_saved", "label": "记住了：女儿每周三 16:30 放学", "created_at": at(0, 19, 2),
     "undoable": True, "undone": False},
    {"id": 56, "kind": "list_changed", "label": "购物清单加了：牛奶、鸡蛋", "created_at": at(0, 9, 10),
     "undoable": True, "undone": False},
    {"id": 55, "kind": "watch_created", "label": "开始盯着：上海→东京 12/20 机票，每 6 小时看一次",
     "created_at": at(-1, 22, 30), "undoable": True, "undone": False},
    {"id": 54, "kind": "expense_added", "label": "记了一笔：餐饮 ¥126.00 和同事晚饭", "created_at": at(-1, 21, 5),
     "undoable": True, "undone": True},
    {"id": 53, "kind": "reminder_created", "label": "设了提醒：工作日 08:55 上班打卡",
     "created_at": at(-1, 22, 10), "undoable": True, "undone": False},
])
ACTIVITIES.sort(key=lambda a: a["created_at"], reverse=True)


def lists_out():
    groups = {}
    for it in LIST_ITEMS:
        groups.setdefault(it["list"], []).append(it)
    return [{"name": n, "items": sorted(items, key=lambda i: i["done"])} for n, items in groups.items()]


def expenses_out(month):
    items = sorted((e for e in EXPENSES if e["spent_at"][:7] == month), key=lambda e: e["spent_at"], reverse=True)
    by = {}
    for e in items:
        by[e["category"]] = by.get(e["category"], 0) + e["amount"]
    return {"month": month, "total": round(sum(e["amount"] for e in items), 2),
            "by_category": [{"category": c, "total": round(t, 2)} for c, t in sorted(by.items(), key=lambda x: -x[1])],
            "items": items}

MEMORIES = [
    {"id": 9, "kind": "plan", "content": "12 月 20 日左右去东京玩三天，想带女儿", "importance": 7,
     "created_at": at(0, 20, 50), "valid_until": at(25, 0, 0)},
    {"id": 8, "kind": "event", "content": "周三下午有个二面，在徐汇", "importance": 8,
     "created_at": at(-1, 18, 0), "valid_until": at(5, 0, 0)},
    {"id": 7, "kind": "preference", "content": "喜欢早上收到当天安排，不喜欢晚上被打扰", "importance": 7,
     "created_at": at(-2, 9, 0), "valid_until": None},
    {"id": 6, "kind": "preference", "content": "咖啡只喝美式，不加糖", "importance": 4,
     "created_at": at(-6, 15, 0), "valid_until": None},
    {"id": 4, "kind": "fact", "content": "女儿每周三 16:30 放学", "importance": 8,
     "created_at": at(0, 19, 2), "valid_until": None},
    {"id": 3, "kind": "fact", "content": "每月 28 号给房东交房租 3200 元", "importance": 8,
     "created_at": at(-3, 10, 0), "valid_until": None},
    {"id": 2, "kind": "fact", "content": "工作日 9 点上班，8:55 前要打卡", "importance": 7,
     "created_at": at(-1, 22, 10), "valid_until": None},
    {"id": 1, "kind": "fact", "content": "对芒果过敏", "importance": 9,
     "created_at": at(-5, 12, 30), "valid_until": None},
]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, f: Path):
        body = f.read_bytes()
        types = {".js": "application/javascript", ".json": "application/json", ".svg": "image/svg+xml"}
        ctype = types.get(f.suffix) or mimetypes.guess_type(f.name)[0] or "text/plain"
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith(("text", "application")) else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            return {}

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path in ("/", "/index.html"):
            return self._file(WEB / "index.html")
        if path == "/runtime.js":
            return self._file(WEB / "runtime.js")
        if path == "/__js":
            # 运行层启动时一次性预载全部 JS，require 才能同步取到
            files = sorted(str(f.relative_to(MP_ROOT)) for f in MP_ROOT.rglob("*.js") if "node_modules" not in f.parts)
            return self._json(files)
        if path.startswith("/mp/"):
            f = (MP_ROOT / path[4:]).resolve()
            if MP_ROOT in f.parents and f.is_file():
                return self._file(f)
            return self._json({"detail": "not found"}, 404)
        if path == "/api/me":
            return self._json({"user": USER, "config": CONFIG})
        if path == "/api/messages":
            if "before_id" in query:
                return self._json({"items": [], "has_more": False})
            host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
            return self._json({"items": [msg_out(m, host) for m in MESSAGES], "has_more": False})
        if path == "/api/lists":
            return self._json({"lists": lists_out()})
        if path == "/api/expenses":
            m = re.search(r"month=(\d{4}-\d{2})", query)
            return self._json(expenses_out(m.group(1) if m else NOW.strftime("%Y-%m")))
        if path == "/api/habits":
            return self._json({"items": HABITS})
        if path == "/api/invites":
            return self._json({"items": [i for i in INVITES.values() if i["mine"]]})
        m = re.fullmatch(r"/api/invites/([\w-]+)", path)
        if m:
            inv = INVITES.get(m.group(1))
            return self._json(inv) if inv else self._json({"detail": "邀请不存在或已失效"}, 404)
        if path == "/api/board":
            pending = [o for o in OCCURRENCES.values() if o["status"] in ("sent", "pending")]
            recent = sorted((o for o in OCCURRENCES.values() if o["status"] not in ("sent", "pending")),
                            key=lambda o: o["scheduled_at"], reverse=True)
            upcoming = sorted((r for r in REMINDERS if r["status"] == "active"), key=lambda r: r["next_fire_at"])
            return self._json({
                "proposals": [p for p in PROPOSALS.values() if p["status"] == "pending"],
                "pending": pending,
                "tasks": sorted(TASKS, key=lambda t: t["created_at"], reverse=True),
                "watches": [w for w in WATCHES if w["status"] == "active"],
                "upcoming": upcoming, "recent": recent, "usage": USAGE,
                "goals": sorted((goal_out(g, False) for g in GOALS if g["status"] == "active"),
                                key=lambda g: (g["next_step"] or {}).get("due") or "9999")[:5]})
        if path == "/api/activities":
            m = re.search(r"before_id=(\d+)", query)
            items = [a for a in ACTIVITIES if not m or a["id"] < int(m.group(1))]
            lm = re.search(r"limit=(\d+)", query)
            limit = int(lm.group(1)) if lm else 30
            return self._json({"items": items[:limit], "has_more": len(items) > limit})
        m = re.fullmatch(r"/api/occurrences/(\d+)", path)
        if m and int(m.group(1)) in OCCURRENCES:
            return self._json(OCCURRENCES[int(m.group(1))])
        if path == "/api/memories":
            return self._json({"profile": PROFILE, "items": MEMORIES})
        if path == "/api/tasks":
            return self._json({"items": sorted(TASKS, key=lambda t: t["created_at"], reverse=True)})
        if path == "/api/intents":
            return self._json({"items": INTENTS})
        if path == "/api/skills":
            return self._json({"items": SKILLS})
        if path == "/api/goals":
            status = (parse_qs(query).get("status") or ["active"])[0]
            items = [goal_out(g) for g in GOALS if status == "all" or g["status"] == status]
            return self._json({"items": items})
        m = re.fullmatch(r"/api/goals/(\d+)", path)
        if m:
            g = _goal(int(m.group(1)))
            return self._json(goal_out(g)) if g else self._json({"detail": "找不到这个目标"}, 404)
        if path == "/api/docs":
            q = unquote((parse_qs(query).get("q") or [""])[0]).strip()
            items = sorted((d for d in DOCS if not q or q in d["title"] or q in d["content"]),
                           key=lambda d: d["updated_at"], reverse=True)
            return self._json({"items": [doc_out(d) for d in items]})
        m = re.fullmatch(r"/api/docs/(\d+)", path)
        if m:
            d = _doc(int(m.group(1)))
            return self._json(doc_out(d, True)) if d else self._json({"detail": "这份文档找不到了"}, 404)
        if re.fullmatch(r"/api/docs/(\d+)/file", path):
            return self._json({"detail": "预览里不生成 Word 文件"}, 404)
        return self._json({"detail": "not found"}, 404)

    def do_POST(self):
        path = self.path.partition("?")[0]
        body = self._body()
        if path == "/api/auth/login":
            return self._json({"token": "preview-token", "user": USER, "config": CONFIG})
        if path == "/api/subscriptions":
            USER["credits"] += 1
            return self._json({"credits": USER["credits"]})
        m = re.fullmatch(r"/api/occurrences/(\d+)/(confirm|snooze)", path)
        if m and int(m.group(1)) in OCCURRENCES:
            o = OCCURRENCES[int(m.group(1))]
            if m.group(2) == "confirm":
                o["status"], o["confirmed_at"] = "confirmed", datetime.now(TZ).isoformat(timespec="seconds")
            else:
                o["status"], o["nag_count"] = "pending", 0
                o["scheduled_at"] = (datetime.now(TZ) + timedelta(minutes=int(body.get("minutes") or 10))).isoformat(
                    timespec="seconds")
            return self._json(o)
        if path == "/api/chat":
            return self._chat(body.get("text", ""), body.get("attachment_ids") or [])
        if path == "/api/lists/items":
            item = {"id": _new_id("item"), "list": body.get("list") or "待办", "content": body.get("content", ""),
                    "done": False, "created_at": datetime.now(TZ).isoformat(timespec="seconds"), "done_at": None}
            LIST_ITEMS.append(item)
            return self._json(item)
        if path == "/api/expenses":
            e = {"id": _new_id("expense"), "amount": float(body.get("amount") or 0),
                 "category": body.get("category") or "其他", "note": body.get("note") or "",
                 "spent_at": body.get("spent_at") or datetime.now(TZ).isoformat(timespec="seconds")}
            EXPENSES.append(e)
            return self._json(e)
        if path == "/api/habits":
            h = {"id": _new_id("habit"), "name": body.get("name") or "新习惯", "remind_time": body.get("remind_time"),
                 "streak": 0, "total": 0, "done_today": False, "last7": [False] * 7}
            HABITS.append(h)
            return self._json(h)
        m = re.fullmatch(r"/api/habits/(\d+)/checkin", path)
        if m:
            h = next((x for x in HABITS if x["id"] == int(m.group(1))), None)
            if not h:
                return self._json({"detail": "找不到这个习惯"}, 404)
            if not h["done_today"]:
                h.update(done_today=True, streak=h["streak"] + 1, total=h["total"] + 1, last7=h["last7"][:-1] + [True])
            return self._json(h)
        m = re.fullmatch(r"/api/invites/([\w-]+)/accept", path)
        if m:
            inv = INVITES.get(m.group(1))
            if not inv:
                return self._json({"detail": "邀请不存在或已失效"}, 404)
            inv["status"] = "accepted"
            return self._json({"reminder": {"id": 30, "title": inv["title"], "note": inv["note"], "kind": "notify",
                                            "at": None, "repeat": None, "repeat_text": inv["rule_text"],
                                            "next_fire_at": at(1, 22, 0), "require_confirm": True,
                                            "status": "active", "from_label": inv["from_label"]}})
        m = re.fullmatch(r"/api/proposals/(\d+)/(approve|reject)", path)
        if m:
            pid = int(m.group(1))
            if pid not in PROPOSALS:
                return self._json({"detail": "这张卡片不存在"}, 404)
            p, actions = decide_proposal(pid, m.group(2) == "approve", body.get("indexes"))
            return self._json({"proposal": p, "actions": actions} if m.group(2) == "approve" else {"proposal": p})
        m = re.fullmatch(r"/api/activities/(\d+)/undo", path)
        if m:
            a = next((x for x in ACTIVITIES if x["id"] == int(m.group(1))), None)
            if not a:
                return self._json({"detail": "找不到这条记录"}, 404)
            if not a["undoable"]:
                return self._json({"detail": "这件事撤销不了"}, 400)
            a["undone"] = True
            return self._json({"activity": a})
        m = re.fullmatch(r"/api/goals/(\d+)/steps", path)
        if m:
            g = _goal(int(m.group(1)))
            title = (body.get("title") or "").strip()
            if not g or not title:
                return self._json({"detail": "找不到这个目标" if not g else "这一步要写点什么"}, 404 if not g else 400)
            g["steps"].append(_step(_new_id("step"), title[:200], body.get("due")))
            g["updated_at"] = datetime.now(TZ).isoformat(timespec="seconds")
            return self._json(goal_out(g))
        if path in ("/api/upload", "/api/voice"):
            return self._upload(path)
        return self._json({"detail": "not found"}, 404)

    def _upload(self, path):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if path == "/api/voice":
            return self._json({"text": "明天下午三点提醒我去取快递"})
        m = re.search(rb'filename="([^"]*)"', raw)
        name = m.group(1).decode("utf-8", "replace") if m else "文件"
        is_image = bool(re.search(r"\.(jpe?g|png|gif|webp|heic)$", name, re.I))
        host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
        att = {"id": _new_id("att"), "kind": "image" if is_image else "file", "name": name or "文件",
               "size": max(0, n - 300), "url": host + "/mp/assets/avatars/persimmon.png" if is_image else ""}
        return self._json({"attachment": att})

    def do_PATCH(self):
        path = self.path.partition("?")[0]
        body = self._body()
        if path == "/api/memories/profile":
            for k, limit in PROFILE_LIMITS.items():
                if k in body:
                    if len(body[k] or "") > limit:
                        return self._json({"detail": f"超过 {limit} 字的上限了"}, 400)
                    PROFILE[k] = body[k] or ""
            PROFILE["updated_at"] = datetime.now(TZ).isoformat(timespec="seconds")
            return self._json(PROFILE)
        now = datetime.now(TZ).isoformat(timespec="seconds")
        m = re.fullmatch(r"/api/goals/(\d+)/steps/(\d+)", path)
        if m:
            g = _goal(int(m.group(1)))
            st = g and next((x for x in g["steps"] if x["id"] == int(m.group(2))), None)
            if not st:
                return self._json({"detail": "找不到这一步"}, 404)
            if "done" in body:
                st["done"] = bool(body["done"])
                st["done_at"] = now if st["done"] else None
            if body.get("title"):
                st["title"] = body["title"][:200]
            if "due" in body:
                st["due"] = body["due"]
            g["updated_at"] = now
            return self._json(goal_out(g))
        m = re.fullmatch(r"/api/goals/(\d+)", path)
        if m:
            g = _goal(int(m.group(1)))
            if not g:
                return self._json({"detail": "找不到这个目标"}, 404)
            for k in ("title", "why", "target_date", "checkin_days", "note"):
                if k in body:
                    g[k] = body[k]
            if body.get("status") in ("active", "done", "dropped"):
                g["status"] = body["status"]
                g["finished_at"] = None if g["status"] == "active" else now
            g["updated_at"] = now
            return self._json(goal_out(g))
        m = re.fullmatch(r"/api/docs/(\d+)", path)
        if m:
            d = _doc(int(m.group(1)))
            if not d:
                return self._json({"detail": "这份文档找不到了"}, 404)
            for k in ("title", "content"):
                if body.get(k):
                    d[k] = body[k]
            d["updated_at"] = now
            return self._json(doc_out(d, True))
        m = re.fullmatch(r"/api/lists/items/(\d+)", path)
        if m:
            it = next((x for x in LIST_ITEMS if x["id"] == int(m.group(1))), None)
            if not it:
                return self._json({"detail": "找不到这一项"}, 404)
            if "done" in body:
                it["done"] = bool(body["done"])
                it["done_at"] = datetime.now(TZ).isoformat(timespec="seconds") if it["done"] else None
            if body.get("content"):
                it["content"] = body["content"]
            return self._json(it)
        for k in ("timezone", "nag_interval_min", "nag_max", "city", "followups", "weekly_preview",
                  "agent_name", "agent_style", "avatar", "onboarded", "proactive", "quiet_start", "quiet_end"):
            if k in body:
                USER[k] = body[k]
        return self._json({"user": USER, "config": CONFIG})

    def do_DELETE(self):
        path = self.path.partition("?")[0]
        m = re.fullmatch(r"/api/goals/(\d+)/steps/(\d+)", path)
        if m:
            g = _goal(int(m.group(1)))
            if not g:
                return self._json({"detail": "找不到这个目标"}, 404)
            g["steps"] = [x for x in g["steps"] if x["id"] != int(m.group(2))]
            return self._json(goal_out(g))
        for pattern, store in ((r"/api/goals/(\d+)", GOALS), (r"/api/docs/(\d+)", DOCS)):
            m = re.fullmatch(pattern, path)
            if m:
                store[:] = [x for x in store if x["id"] != int(m.group(1))]
                return self._json({"ok": True})
        m = re.fullmatch(r"/api/reminders/(\d+)", path)
        if m:
            WATCHES[:] = [w for w in WATCHES if w["id"] != int(m.group(1))]
        m = re.fullmatch(r"/api/intents/(\d+)", path)
        if m:
            for it in INTENTS:
                if it["id"] == int(m.group(1)):
                    it["state"] = "cancelled"
        for pattern, store in ((r"/api/tasks/(\d+)", TASKS), (r"/api/memories/(\d+)", MEMORIES)):
            m = re.fullmatch(pattern, path)
            if m:
                store[:] = [x for x in store if x["id"] != int(m.group(1))]
        for pattern, store in ((r"/api/lists/items/(\d+)", LIST_ITEMS), (r"/api/expenses/(\d+)", EXPENSES),
                               (r"/api/habits/(\d+)", HABITS)):
            m = re.fullmatch(pattern, path)
            if m:
                store[:] = [x for x in store if x["id"] != int(m.group(1))]
        return self._json({"ok": True})

    def _chat(self, text, attachment_ids):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def send(event, data):
            payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
            self.wfile.write(f"{len(payload):x}\r\n".encode() + payload + b"\r\n")
            self.wfile.flush()

        send("status", {"text": "正在想…"})
        time.sleep(0.4)
        pending = next((p for p in PROPOSALS.values() if p["status"] == "pending"), None)
        if text.strip() in ("好", "好的", "可以", "办吧") and pending:
            send("status", {"text": "正在办…"})
            time.sleep(0.5)
            p, actions = decide_proposal(pending["id"], True)
            send("action", {"type": "proposal_decided", "proposal": p})
            for a in actions:
                send("action", a)
            reply = "都办好了：家长会和签回执都设了提醒，带回执单记进了待办。"
        elif "目标" in text or "考过" in text:
            send("status", {"text": "正在拆步骤…"})
            time.sleep(0.5)
            now = datetime.now(TZ).isoformat(timespec="seconds")
            g = {"id": _new_id("goal"), "title": "每周跑 3 次，坚持 12 周", "why": "", "target_date": ymd(84),
                 "status": "active", "checkin_days": 7, "note": "", "created_at": now, "updated_at": now,
                 "finished_at": None,
                 "steps": [_step(_new_id("step"), "买一双合脚的跑鞋", ymd(2)),
                           _step(_new_id("step"), "第 1–4 周：每次 3 公里，配速不管", ymd(28)),
                           _step(_new_id("step"), "第 5–8 周：每次 5 公里", ymd(56)),
                           _step(_new_id("step"), "第 9–12 周：周末一次 8 公里", ymd(84))]}
            GOALS.append(g)
            send("action", {"type": "goal_created", "goal": goal_out(g)})
            reply = "好，拆成了 4 步，每周日晚上我来问一次进展。要给每周一、三、五早上设个跑步提醒吗？"
        elif "请假" in text or "写" in text:
            send("status", {"text": "正在写…"})
            time.sleep(0.6)
            now = datetime.now(TZ).isoformat(timespec="seconds")
            d = dict(DOCS[0], id=_new_id("doc"), created_at=now, updated_at=now)
            DOCS.append(d)
            send("action", {"type": "doc_saved", "doc": doc_out(d), "updated": False})
            reply = "写好了，你看下，要改哪里直接说。"
        elif "天气" in text:
            send("status", {"text": "正在查天气…"})
            time.sleep(0.6)
            reply = "上海明天小雨，12–16°C，早上出门记得带伞。"
        elif "盯" in text:
            send("status", {"text": "正在设置…"})
            time.sleep(0.4)
            w = {"id": 40, "title": "上海→东京 12/20 机票", "note": "", "kind": "watch", "at": None,
                 "repeat": {"freq": "hourly", "time": "09:00", "every": 6, "weekdays": None, "day": None},
                 "repeat_text": "每 6 小时", "next_fire_at": at(0, 23, 0), "require_confirm": False,
                 "status": "active", "from_label": None,
                 "watch": {"check": "最低价降到 1500 以下就告诉我", "last_status": None, "checked_at": None,
                           "stop_after_notify": True, "ends_at": None}}
            send("action", {"type": "watch_created", "reminder": w})
            reply = "好，我每 6 小时看一次上海飞东京 12 月 20 日的价格，降到 1500 以下就告诉你。"
        elif "下次" in text:
            send("status", {"text": "记下约定…"})
            time.sleep(0.3)
            it = {"id": 9, "triggers": ["王总"], "note": "提到王总时提醒：他喜欢喝茶，别送酒", "fires": 0,
                  "max_fires": 3, "state": "armed", "expires_at": at(90, 0, 0)}
            send("action", {"type": "intent_created", "intent": it})
            reply = "记下了：以后你一提到王总，我就提醒你他喜欢喝茶、别送酒。"
        elif "研究" in text or "查一下" in text:
            send("status", {"text": "安排到后台…"})
            time.sleep(0.3)
            t = {"id": 6, "goal": text.strip()[:40] or "查资料", "status": "queued", "progress": "", "result": "",
                 "created_at": datetime.now(TZ).isoformat(timespec="seconds"), "finished_at": None}
            TASKS.append(t)
            send("action", {"type": "task_started", "task": t})
            reply = "好，这件事放到后台慢慢查，办好了告诉你。进度在看板「后台在办」里能看到。"
        elif "妈" in text:
            invite = dict(INVITE_MOM, token="inv-new", status="pending", last_status=None)
            send("action", {"type": "invite_created", "invite": invite})
            reply = "好，卡片在下面，点「发给妈妈」转给她，她点一下就生效。之后她确认了或者忘了，我都告诉你。"
        elif "买" in text:
            send("action", {"type": "list_changed", "list": "购物", "added": ["牛奶", "鸡蛋"], "done": [], "removed": []})
            reply = "记进购物清单了：牛奶、鸡蛋。"
        elif "花了" in text:
            e = {"id": _new_id("expense"), "amount": 32.5, "category": "餐饮", "note": "午饭",
                 "spent_at": datetime.now(TZ).isoformat(timespec="seconds")}
            EXPENSES.append(e)
            send("action", {"type": "expense_added", "expense": e})
            reply = "记上了：餐饮 32.50 元。这个月吃饭一共花了 586 元。"
        elif attachment_ids:
            send("status", {"text": "正在看你发的图…"})
            time.sleep(0.8)
            pid = _new_id("proposal")
            PROPOSALS[pid] = {"id": pid, "summary": "从这张通知里找到这些，要我办吗？",
                              "items": [{"index": 0, "label": "设提醒：12月3日（周三）14:00 家长会"},
                                        {"index": 1, "label": "前一天 20:00 提醒你签好回执"},
                                        {"index": 2, "label": "记进待办：带回执单"}],
                              "status": "pending", "results": [], "decided_at": None}
            send("action", {"type": "proposal_created", "proposal": PROPOSALS[pid]})
            reply = "是学校发的家长会通知。我找到三件事，你看要我办哪些："
        else:
            reminder = {"id": 19, "title": "给妈妈打电话", "note": "", "kind": "notify", "at": at(1, 19, 0),
                        "repeat": None, "repeat_text": "", "next_fire_at": at(1, 19, 0),
                        "require_confirm": True, "status": "active", "from_label": None}
            send("action", {"type": "reminder_created", "reminder": reminder})
            reply = "设好了：明天（周日）19:00 提醒你给妈妈打电话，打完回我一声。"
        for i in range(0, len(reply), 3):
            send("delta", {"text": reply[i:i + 3]})
            time.sleep(0.04)
        send("done", {"message_id": 14, "user_message_id": 13, "text": reply})
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


if __name__ == "__main__":
    print(f"预览：http://127.0.0.1:{PORT}/?page=pages/chat/index", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
