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
PORT = int(__import__("os").environ.get("MP_PREVIEW_PORT", "8765"))  # 两个预览同时开时换个端口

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
        "agent_name": "记事柴", "agent_style": "gentle", "user_title": "", "avatar": "shiba", "onboarded": True,
        "proactive": True, "quiet_start": "23:00", "quiet_end": "08:00",
        "werun": True, "step_goal": 8000, "reflection": True, "reflection_time": "21:30",
        "is_member": False, "member_until": None}
# PATCH /api/me 会改这些；首次设置页可以直接打开 ?page=pages/onboarding/index 看
CONFIG = {"agent_name": "记事柴", "oa_name": "Foldie记事柴", "oa_username": "gh_foldie_preview", "reminder_template_id": "tmpl_preview", "membership": True, "referral_days": 7}

# 会员（GET /api/member）：免费用户，今天用了 3/5 条，月卡、年卡能买。会员页 ?page=pages/member/index
MEMBER = {"enabled": True, "is_member": False, "member_until": None,
          "messages_today": 2, "messages_limit": 5, "messages_left": 3,
          "free_daily_messages": 5, "member_daily_messages": 200,
          "member_features": ["早报", "自动化", "后台任务", "邮箱", "录音纪要", "关注的话题", "到点替你查好内容", "晚间复盘", "主动找你"],
          "products": [{"id": "month_vip", "name": "月卡", "days": 31, "price": 2800},
                       {"id": "quater_vip", "name": "季卡", "days": 93, "price": 6800},
                       {"id": "year_vip", "name": "年卡", "days": 365, "price": 19800}],
          "can_buy": True}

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
        elif "saved_id" in a:
            it = _saved(a["saved_id"])
            if it:
                actions.append({"type": a["type"], "item": saved_out(it, host)})
        elif "person_id" in a:
            p = _person(a["person_id"])
            if p:
                actions.append(dict({k: v for k, v in a.items() if k != "person_id"}, person=person_out(p)))
        elif "space_id" in a:
            sp = _space(a["space_id"])
            if sp:
                actions.append({"type": a["type"], "space": space_out(sp, host, False)})
        elif "bill_id" in a:
            b = next((x for x in BILLS if x["id"] == a["bill_id"]), None)
            if b:
                actions.append({"type": a["type"], "bill": bill_out(b)})
        elif a.get("type") == "image_created":
            att = dict(a["attachment"], url=a["attachment"]["url"].replace("{host}", host))
            actions.append(dict(a, attachment=att))
        elif a.get("type") in ("code_ran", "browsed"):
            actions.append(_hostify(a, host))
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
            "step": 100, "goal": 100, "doc": 200, "person": 100, "saved": 100, "bill": 100}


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

# ---------- 第七批：收藏、人、邮箱、做图 ----------

# 公历日期 → 「农历写法|农历 MM-DD」。用 lunar_python 预先算好，只覆盖预览要用到的这几十天
_LUNAR_RAW = (
    "2026-11-20=十月十二|10-12 2026-11-21=十月十三|10-13 2026-11-22=十月十四|10-14 2026-11-23=十月十五|10-15 2026-11-24=十月十六|10-16 2026-11-25=十月十七|10-17 "
    "2026-11-26=十月十八|10-18 2026-11-27=十月十九|10-19 2026-11-28=十月二十|10-20 2026-11-29=十月廿一|10-21 2026-11-30=十月廿二|10-22 2026-12-01=十月廿三|10-23 "
    "2026-12-02=十月廿四|10-24 2026-12-03=十月廿五|10-25 2026-12-04=十月廿六|10-26 2026-12-05=十月廿七|10-27 2026-12-06=十月廿八|10-28 2026-12-07=十月廿九|10-29 "
    "2026-12-08=十月三十|10-30 2026-12-09=冬月初一|11-01 2026-12-10=冬月初二|11-02 2026-12-11=冬月初三|11-03 2026-12-12=冬月初四|11-04 2026-12-13=冬月初五|11-05 "
    "2026-12-14=冬月初六|11-06 2026-12-15=冬月初七|11-07 2026-12-16=冬月初八|11-08 2026-12-17=冬月初九|11-09 2026-12-18=冬月初十|11-10 2026-12-19=冬月十一|11-11 "
    "2026-12-20=冬月十二|11-12 2026-12-21=冬月十三|11-13 2026-12-22=冬月十四|11-14 2026-12-23=冬月十五|11-15 2026-12-24=冬月十六|11-16 2026-12-25=冬月十七|11-17 "
    "2026-12-26=冬月十八|11-18 2026-12-27=冬月十九|11-19 2026-12-28=冬月二十|11-20 2026-12-29=冬月廿一|11-21 2026-12-30=冬月廿二|11-22 2026-12-31=冬月廿三|11-23 "
    "2027-01-01=冬月廿四|11-24 2027-01-02=冬月廿五|11-25 2027-01-03=冬月廿六|11-26 2027-01-04=冬月廿七|11-27 2027-01-05=冬月廿八|11-28 2027-01-06=冬月廿九|11-29 "
    "2027-01-07=冬月三十|11-30 2027-01-08=腊月初一|12-01 2027-01-09=腊月初二|12-02 2027-01-10=腊月初三|12-03 2027-01-11=腊月初四|12-04 2027-01-12=腊月初五|12-05 "
    "2027-01-13=腊月初六|12-06 2027-01-14=腊月初七|12-07 2027-01-15=腊月初八|12-08 2027-01-16=腊月初九|12-09 2027-01-17=腊月初十|12-10 2027-01-18=腊月十一|12-11 "
    "2027-01-19=腊月十二|12-12 2027-01-20=腊月十三|12-13 2027-01-21=腊月十四|12-14 2027-01-22=腊月十五|12-15 2027-01-23=腊月十六|12-16 2027-01-24=腊月十七|12-17 "
    "2027-01-25=腊月十八|12-18 2027-01-26=腊月十九|12-19 2027-01-27=腊月二十|12-20 2027-01-28=腊月廿一|12-21 2027-01-29=腊月廿二|12-22 2027-01-30=腊月廿三|12-23 "
    "2027-01-31=腊月廿四|12-24 "
)
LUNAR = dict(x.split("=") for x in _LUNAR_RAW.split())
_LUNAR_MONTHS = ["正", "二", "三", "四", "五", "六", "七", "八", "九", "十", "冬", "腊"]
_DIGITS = "零一二三四五六七八九十"


def lunar_name(md):
    m, d = int(md[:2]), int(md[3:])
    if d <= 10:
        day = "初" + _DIGITS[d]
    elif d < 20:
        day = "十" + _DIGITS[d - 10]
    elif d == 20:
        day = "二十"
    elif d < 30:
        day = "廿" + _DIGITS[d - 20]
    else:
        day = "三十"
    return "农历" + _LUNAR_MONTHS[m - 1] + "月" + day


SAVED_KIND = {"link": "文章", "image": "图片", "file": "文件", "note": "随手记"}
SAVED = [
    {"id": 21, "kind": "link", "title": "睡不好的人，先别急着吃褪黑素", "url": "https://mp.weixin.qq.com/s/sleep-demo",
     "source": "丁香医生", "tags": ["睡眠", "健康"], "note": "", "image": None, "created_at": at(0, 21, 30),
     "summary": "- 褪黑素主要对倒时差有用，对普通失眠帮助不大\n- 先固定起床时间，比固定入睡时间管用\n- 睡前 1 小时不看手机，卧室只用来睡觉",
     "content": "很多人睡不好，第一反应是买褪黑素。\n\n但研究发现，褪黑素对倒时差、轮班工作的人有用，对普通失眠的效果很有限……\n\n真正管用的是三件小事：固定起床时间；白天晒太阳；睡前一小时放下手机。\n\n如果连续三个月每周有三晚以上睡不着，建议去医院睡眠科看看。"},
    {"id": 22, "kind": "image", "title": "体检报告第 2 页", "url": None, "source": "", "tags": ["体检"], "note": "明年复查记得带",
     "image": "{host}/mock/photo.svg", "created_at": at(-1, 20, 15),
     "summary": "- 总胆固醇 5.8 mmol/L，略高于参考范围\n- 医生建议半年后复查血脂",
     "content": "总胆固醇 5.8 mmol/L（参考 <5.2）\n甘油三酯 1.4 mmol/L\n低密度脂蛋白 3.6 mmol/L（参考 <3.4）\n建议：低脂饮食，半年后复查。"},
    {"id": 23, "kind": "file", "title": "租房合同（2026）.pdf", "url": None, "source": "", "tags": ["租房", "合同"], "note": "",
     "image": None, "created_at": at(-3, 21, 0),
     "summary": "- 租期到 2027 年 3 月 31 日\n- 押一付三，月租 3200 元，每月 28 日前付\n- 提前退租要提前 30 天书面通知",
     "content": "甲方（出租方）：……\n乙方（承租方）：……\n租期自 2026 年 4 月 1 日至 2027 年 3 月 31 日……"},
    {"id": 24, "kind": "link", "title": "我的 2026 年度效率工具清单", "url": "https://sspai.com/post/demo", "source": "少数派",
     "tags": ["效率"], "note": "", "image": None, "created_at": at(-5, 22, 40),
     "summary": "- 笔记从三个 App 收拢到一个\n- 日程和待办分开放\n- 每周日晚上做一次清空",
     "content": "今年我把工具做了一次大减法……"},
    {"id": 25, "kind": "note", "title": "周末去宜家要买的", "url": None, "source": "", "tags": ["购物"], "note": "",
     "image": None, "created_at": at(-6, 12, 10),
     "summary": "- 衣柜收纳盒 ×4\n- 床头灯\n- 30 厘米宽的置物架", "content": "衣柜收纳盒 ×4、床头灯、30 厘米宽的置物架"},
    {"id": 26, "kind": "link", "title": "电饭煲就能做的 10 道快手菜", "url": "https://www.xiachufang.com/demo", "source": "下厨房",
     "tags": ["做饭"], "note": "", "image": None, "created_at": at(-9, 19, 0),
     "summary": "- 腊肠焖饭、番茄牛腩、蒸鸡翅最省事\n- 米和水 1:1.2，菜铺在上面一起煮",
     "content": "1. 腊肠焖饭……\n2. 番茄牛腩……"},
]


def saved_out(it, host, with_content=False):
    out = {k: v for k, v in it.items() if k not in ("content", "image")}
    out["kind_text"] = SAVED_KIND.get(it["kind"], "收藏")
    out["image_url"] = it["image"].replace("{host}", host) if it.get("image") else None
    if with_content:
        out["content"] = it["content"]
    return out


def _saved(sid):
    return next((x for x in SAVED if x["id"] == sid), None)


PEOPLE = [
    {"id": 5, "name": "妈妈", "relation": "家人", "aliases": ["老妈"],
     # 农历生日正好在 5 天后（预览跑在表外的日子时退回一个固定的农历日期）
     "dates": [{"label": "生日", "date": LUNAR.get(ymd(5), "十月廿六|10-26").split("|")[1], "lunar": True}],
     "notes": ["喜欢喝普洱", "膝盖不好，不爱爬楼", "每天早上 8 点吃降压药"], "last_contact_at": at(-6, 19, 0),
     "contact_every_days": 7, "created_at": at(-20, 20, 0), "updated_at": at(0, 21, 50)},
    {"id": 8, "name": "朵朵", "relation": "家人", "aliases": ["女儿"],
     "dates": [{"label": "生日", "date": "2018-" + ymd(19)[5:], "lunar": False}],
     "notes": ["周三 16:30 放学", "喜欢恐龙和乐高", "对芒果过敏"], "last_contact_at": None,
     "contact_every_days": 0, "created_at": at(-20, 20, 5), "updated_at": at(-2, 21, 0)},
    {"id": 6, "name": "王总", "relation": "客户", "aliases": [], "dates": [],
     "notes": ["不喝酒，喜欢喝茶", "孩子明年高考"], "last_contact_at": at(-41, 15, 0),
     "contact_every_days": 30, "created_at": at(-30, 10, 0), "updated_at": at(-4, 18, 0)},
    {"id": 7, "name": "小林", "relation": "同事", "aliases": [],
     "dates": [{"label": "生日", "date": "03-15", "lunar": False}],
     "notes": ["方案负责人", "不吃香菜"], "last_contact_at": at(0, 10, 0),
     "contact_every_days": 0, "created_at": at(-15, 9, 0), "updated_at": at(-1, 18, 0)},
]


def _date_out(d):
    from datetime import date as _date

    today = NOW.date()
    raw = d["date"]
    md = raw[-5:]
    year = int(raw[:4]) if len(raw) == 10 else None
    nxt = None
    if d.get("lunar"):
        for k in sorted(LUNAR):
            if k >= today.isoformat() and LUNAR[k].split("|")[1] == md:
                nxt = _date.fromisoformat(k)
                break
        text = lunar_name(md)
    else:
        m, dd = int(md[:2]), int(md[3:])
        for y in (today.year, today.year + 1):
            try:
                c = _date(y, m, dd)
            except ValueError:
                continue
            if c >= today:
                nxt = c
                break
        text = ""
    return {"label": d["label"], "date": raw, "lunar": bool(d.get("lunar")), "date_text": text,
            "next": nxt.isoformat() if nxt else None, "next_text": due_text(nxt.isoformat()) if nxt else "",
            "days_left": (nxt - today).days if nxt else None, "age": (nxt.year - year) if (nxt and year) else None}


def person_out(p):
    dates = [_date_out(d) for d in p["dates"]]
    upcoming = [d for d in dates if d["next"]]
    nxt = min(upcoming, key=lambda d: d["days_left"]) if upcoming else None
    due = False
    if p["contact_every_days"] and p["last_contact_at"]:
        due = (NOW - datetime.fromisoformat(p["last_contact_at"])).days >= p["contact_every_days"]
    return dict(p, dates=dates, next_date=nxt, contact_due=due)


def _person(pid):
    return next((x for x in PEOPLE if x["id"] == pid), None)


def people_sorted():
    outs = [person_out(p) for p in PEOPLE]
    return sorted(outs, key=lambda o: ((o["next_date"] or {}).get("days_left", 999), -len(o["updated_at"] or "")))


MAIL_PROVIDERS = [
    {"id": "qq", "name": "QQ 邮箱", "domains": ["qq.com", "foxmail.com"],
     "help": "QQ 邮箱网页版 → 设置 → 账号 → 开启 IMAP/SMTP 服务，按提示发短信后生成授权码"},
    {"id": "163", "name": "163 邮箱", "domains": ["163.com"],
     "help": "163 邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务，新增授权密码"},
    {"id": "126", "name": "126 邮箱", "domains": ["126.com"],
     "help": "126 邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务，新增授权密码"},
    {"id": "exmail", "name": "企业微信邮箱", "domains": [],
     "help": "企业微信邮箱网页版 → 设置 → 客户端设置 → 开启 IMAP/SMTP，生成客户端专用密码"},
    {"id": "outlook", "name": "Outlook", "domains": ["outlook.com", "hotmail.com", "live.com"],
     "help": "微软账户 → 安全 → 高级安全选项 → 应用密码（需要先开两步验证）"},
]
MAIL = {"account": {"address": "me@qq.com", "provider": "QQ 邮箱", "status": "ok", "last_error": "",
                    "last_checked_at": at(0, 8, 30), "digest": True, "digest_time": "08:30", "can_send": False}}

EMAILS = [
    {"uid": "1201", "from": "招商银行信用卡", "from_addr": "ccsvc@message.cmbchina.com", "subject": "您的 11 月电子账单",
     "date": at(-1, 9, 12), "snippet": "本期应还 3,215.40 元，到期还款日 12 月 8 日", "unread": True},
    {"uid": "1188", "from": "中国移动", "from_addr": "10086@139.com", "subject": "11 月话费账单",
     "date": at(-3, 10, 0), "snippet": "本月消费 128.00 元，已自动扣款", "unread": False},
    {"uid": "1175", "from": "国家电网", "from_addr": "notice@sgcc.com.cn", "subject": "电费账单提醒",
     "date": at(-6, 8, 30), "snippet": "本期电费 236.50 元，请于 12 月 15 日前缴纳", "unread": True},
]
CARD_ATTACHMENT = {"id": 91, "kind": "image", "name": "生日贺卡.png", "size": 182000, "url": "{host}/mock/card.svg"}


def library_out(host):
    month = NOW.strftime("%Y-%m")
    upcoming = []
    for o in people_sorted():
        for d in o["dates"]:
            if d["next"] is not None and d["days_left"] <= 30:
                upcoming.append({"person_id": o["id"], "name": o["name"], "label": d["label"],
                                 "next_text": d["next_text"], "days_left": d["days_left"], "lunar": d["lunar"]})
    upcoming.sort(key=lambda x: x["days_left"])
    recent = [{"type": "saved", "id": s["id"], "title": s["title"],
               "subtitle": " · ".join(x for x in (SAVED_KIND.get(s["kind"]), s["source"]) if x), "at": s["created_at"]}
              for s in SAVED]
    recent += [{"type": "doc", "id": d["id"], "title": d["title"], "subtitle": KIND_TEXT.get(d["kind"], "文档"),
                "at": d["updated_at"]} for d in DOCS]
    recent += [{"type": "person", "id": p["id"], "title": p["name"], "subtitle": "人 · " + (p["notes"][-1] if p["notes"] else ""),
                "at": p["updated_at"]} for p in PEOPLE]
    recent.sort(key=lambda r: r["at"], reverse=True)
    return {
        "counts": {"saved": len(SAVED), "docs": len(DOCS), "people": len(PEOPLE),
                   "goals": sum(1 for g in GOALS if g["status"] == "active"),
                   "lists": sum(1 for i in LIST_ITEMS if not i["done"]), "habits": len(HABITS),
                   "memories": len(MEMORIES),
                   "expenses_month": round(sum(e["amount"] for e in EXPENSES if e["spent_at"][:7] == month), 2)},
        "upcoming_dates": upcoming[:3],
        "recent": recent[:5],
        "mail": MAIL["account"],
    }


# 聊天记录里的第七批卡片
ACTIONS.update({
    38: [{"type": "item_saved", "saved_id": 21}],
    40: [{"type": "person_saved", "person_id": 5, "created": False, "changes": ["膝盖不好，不爱爬楼"]}],
    42: [{"type": "image_created", "attachment": CARD_ATTACHMENT, "prompt": "暖色、手绘风的生日贺卡，写「妈妈生日快乐」"}],
    44: [{"type": "email_found", "query": "这个月的账单", "emails": EMAILS}],
})
MESSAGES.extend([
    (37, "user", "（转发的文章）睡不好的人，先别急着吃褪黑素", "oa", 0, 21, 30, None),
    (38, "assistant", "存好了。要点是：褪黑素主要对倒时差有用；先固定起床时间更管用。以后问我「那篇讲睡眠的」就能找到。", "oa", 0, 21, 30, None),
    (39, "user", "我妈膝盖不好，不爱爬楼", "mp", 0, 21, 50, None),
    (40, "assistant", "记在妈妈名下了。她生日还有 5 天，要不要我帮你想想送什么？", "mp", 0, 21, 50, None),
    (41, "user", "帮我做张生日贺卡，过几天发给妈妈", "mp", 0, 21, 55, None),
    (42, "assistant", "做好了，点开大图长按就能转发给妈妈。想换个风格或改字跟我说。", "mp", 0, 21, 55, None),
    (43, "user", "查一下邮箱里有没有这个月的账单", "mp", 0, 22, 5, None),
    (44, "assistant", "找到 3 封。最急的是招行信用卡，12 月 8 日前要还 3,215.40 元，要我 12 月 6 日提醒你吗？", "mp", 0, 22, 5, None),
])

CARD_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 760" width="600" height="760">
<defs><linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FCE9DF"/><stop offset="1" stop-color="#F6D3BF"/></linearGradient></defs>
<rect width="600" height="760" fill="url(#bg)"/>
<g fill="#E5673A" opacity="0.18"><circle cx="90" cy="110" r="70"/><circle cx="520" cy="640" r="110"/><circle cx="500" cy="140" r="36"/></g>
<g transform="translate(300 300)">
<rect x="-110" y="-10" width="220" height="120" rx="18" fill="#FFFDF9"/>
<rect x="-110" y="-10" width="220" height="34" rx="14" fill="#E5673A"/>
<rect x="-80" y="-120" width="160" height="110" rx="16" fill="#FFFDF9"/>
<rect x="-80" y="-120" width="160" height="30" rx="14" fill="#F2A07B"/>
<g fill="#1F1C18"><rect x="-46" y="-168" width="8" height="48" rx="4"/><rect x="-4" y="-176" width="8" height="56" rx="4"/><rect x="38" y="-168" width="8" height="48" rx="4"/></g>
<g fill="#F5B83D"><ellipse cx="-42" cy="-182" rx="9" ry="14"/><ellipse cx="0" cy="-190" rx="9" ry="14"/><ellipse cx="42" cy="-182" rx="9" ry="14"/></g>
</g>
<text x="300" y="530" text-anchor="middle" font-family="PingFang SC, sans-serif" font-size="58" font-weight="600" fill="#1F1C18">妈妈生日快乐</text>
<text x="300" y="590" text-anchor="middle" font-family="PingFang SC, sans-serif" font-size="26" fill="#6F695F">膝盖要护好，多出去晒晒太阳</text>
<text x="300" y="690" text-anchor="middle" font-family="PingFang SC, sans-serif" font-size="22" fill="#B4471F">爱你的女儿</text>
</svg>"""

PHOTO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 800" width="600" height="800">
<rect width="600" height="800" fill="#ECE7DD"/>
<rect x="60" y="60" width="480" height="680" rx="10" fill="#FFFFFF"/>
<text x="100" y="130" font-family="PingFang SC, sans-serif" font-size="30" font-weight="600" fill="#1F1C18">体检报告 · 血脂</text>
<g font-family="PingFang SC, sans-serif" font-size="22" fill="#6F695F">
<text x="100" y="200">总胆固醇</text><text x="420" y="200" fill="#C8553D">5.8 ↑</text>
<text x="100" y="250">甘油三酯</text><text x="420" y="250">1.4</text>
<text x="100" y="300">低密度脂蛋白</text><text x="420" y="300" fill="#C8553D">3.6 ↑</text>
<text x="100" y="350">高密度脂蛋白</text><text x="420" y="350">1.3</text>
</g>
<g fill="#ECE7DD"><rect x="100" y="420" width="400" height="14" rx="7"/><rect x="100" y="456" width="340" height="14" rx="7"/><rect x="100" y="492" width="380" height="14" rx="7"/><rect x="100" y="528" width="260" height="14" rx="7"/></g>
</svg>"""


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


# ---------- 第八批：专属页面、钱、家庭、日历 ----------

def _next_month_day(day):
    """下个月（或本月还没到的）某号"""
    y, m = NOW.year, NOW.month
    if NOW.day >= day:
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return f"{y:04d}-{m:02d}-{day:02d}"


BUDGETS = [{"category": "总", "amount": 8000}, {"category": "餐饮", "amount": 2000}, {"category": "购物", "amount": 600}]
BILLS = [
    {"id": 1, "name": "房租", "amount": 3200, "category": "住房", "cycle": "monthly", "next_due": _next_month_day(5),
     "auto_renew": False, "remind_days_before": 1, "note": "转给房东王先生"},
    {"id": 2, "name": "视频会员年费", "amount": 248, "category": "娱乐", "cycle": "yearly", "next_due": ymd(12),
     "auto_renew": True, "remind_days_before": 3, "note": ""},
    {"id": 3, "name": "宽带", "amount": 199, "category": "住房", "cycle": "monthly", "next_due": _next_month_day(15),
     "auto_renew": True, "remind_days_before": 0, "note": ""},
    {"id": 4, "name": "重疾险", "amount": 3600, "category": "保险", "cycle": "yearly", "next_due": ymd(64),
     "auto_renew": False, "remind_days_before": 7, "note": ""},
]


def bill_out(b):
    d = datetime.strptime(b["next_due"], "%Y-%m-%d").date()
    left = (d - NOW.date()).days
    cyc = {"monthly": f"每月 {d.day} 号", "yearly": f"每年 {d.month}月{d.day}日",
           "weekly": "每周" + WEEK_CN[d.weekday()]}.get(b["cycle"], "")
    monthly = b["amount"] if b["cycle"] == "monthly" else (b["amount"] / 12 if b["cycle"] == "yearly" else b["amount"] * 52 / 12)
    return dict(b, cycle_text=cyc, next_due_text=due_text(b["next_due"]), days_left=left, monthly_equiv=round(monthly, 2))


def _month_spent(category=None):
    month = NOW.strftime("%Y-%m")
    return round(sum(e["amount"] for e in EXPENSES if e["spent_at"][:7] == month
                     and (category is None or e["category"] == category)), 2)


def money_out():
    budgets = []
    for b in BUDGETS:
        spent = _month_spent(None if b["category"] == "总" else b["category"])
        pct = round(spent / b["amount"] * 100) if b["amount"] else 0
        budgets.append(dict(b, spent=spent, pct=pct, over=spent > b["amount"]))
    bills = sorted((bill_out(b) for b in BILLS), key=lambda x: x["next_due"])
    exp = expenses_out(NOW.strftime("%Y-%m"))
    return {"month": NOW.strftime("%Y-%m"), "total_spent": _month_spent(), "budgets": budgets, "bills": bills,
            "bills_monthly_total": round(sum(b["monthly_equiv"] for b in bills), 2), "by_category": exp["by_category"]}


FAMILY = {"family": {"id": 2, "name": "我们家",
                     "members": [{"user_id": 1, "label": "我", "is_me": True, "role": "owner"},
                                 {"user_id": 9, "label": "老婆", "is_me": False, "role": "member"}],
                     "lists": ["家庭购物"], "invite_token": "fam-7f3a9c"}}
CALENDAR = {"enabled": True, "url": "https://api.example.com/cal/u1-9f2c4e7b.ics",
            "webcal": "webcal://api.example.com/cal/u1-9f2c4e7b.ics"}

LIST_ITEMS.extend([
    {"id": 31, "list": "家庭购物", "content": "酱油", "done": False, "created_at": at(0, 8, 40), "done_at": None,
     "shared": True, "by": "老婆"},
    {"id": 32, "list": "家庭购物", "content": "朵朵的牛奶", "done": False, "created_at": at(0, 8, 41), "done_at": None,
     "shared": True, "by": "老婆"},
    {"id": 33, "list": "家庭购物", "content": "卷纸", "done": False, "created_at": at(-1, 21, 0), "done_at": None,
     "shared": True, "by": None},
    {"id": 34, "list": "搬家要买的", "content": "大号收纳箱 ×6", "done": False, "created_at": at(-2, 20, 0), "done_at": None},
    {"id": 35, "list": "搬家要买的", "content": "封箱胶带和记号笔", "done": True, "created_at": at(-2, 20, 0),
     "done_at": at(-1, 19, 0)},
    {"id": 36, "list": "搬家要买的", "content": "新家的窗帘", "done": False, "created_at": at(-1, 22, 0), "done_at": None},
])
REMINDERS.append({"id": 26, "title": "确认搬家公司上门时间", "note": "蚂蚁搬家 400-xxx", "kind": "notify", "at": at(3, 10, 0),
                  "repeat": None, "repeat_text": "", "next_fire_at": at(3, 10, 0), "require_confirm": True,
                  "status": "active"})
SAVED.append({"id": 27, "kind": "link", "title": "幼升小：这 5 份材料提前准备好", "url": "https://mp.weixin.qq.com/s/school-demo",
              "source": "上海教育", "tags": ["上学"], "note": "", "image": None, "created_at": at(-4, 21, 0),
              "summary": "- 户口本、房产证原件和复印件\n- 预防接种证要先去社区查验\n- 报名一般在 4 月，材料 3 月备齐",
              "content": "幼升小报名材料清单……"})

SPACES = [
    {"id": 3, "title": "搬家", "icon": "home", "description": "12 月 20 日搬到浦东，周末前订好搬家公司", "pinned": True,
     "updated_at": at(0, 22, 10), "blocks": [
         {"id": "b1", "type": "countdown", "title": "搬家", "date": ymd(21)},
         {"id": "b2", "type": "heading", "text": "搬家前"},
         {"id": "b3", "type": "checklist", "title": "要办的事", "items": [
             {"id": "i1", "text": "比较三家搬家公司，订好时间", "done": True},
             {"id": "i2", "text": "跟物业预约电梯和停车位", "done": False},
             {"id": "i3", "text": "宽带移机（提前 7 天打电话）", "done": False},
             {"id": "i4", "text": "书和冬衣先打包", "done": False}]},
         {"id": "b4", "type": "table", "title": "搬家公司对比", "columns": ["公司", "报价", "车型", "电话"],
          "rows": [["蚂蚁搬家", "1,800", "4.2 米厢货", "400-xxx-1234"], ["货拉拉", "1,450", "3.8 米", "App 下单"],
                   ["好邻居", "2,100", "4.2 米 + 拆装", "138xxxx5678"]]},
         {"id": "b5", "type": "list", "live": True, "title": "搬家要买的", "list": "搬家要买的"},
         {"id": "b6", "type": "reminders", "live": True, "title": "相关提醒", "keyword": "搬家"},
         {"id": "b7", "type": "contacts", "title": "联系人", "items": [
             {"name": "房东王先生", "phone": "13800000000", "note": "退押金找他"},
             {"name": "新小区物业", "phone": "021-5000xxxx", "note": "预约电梯"},
             {"name": "蚂蚁搬家 李师傅", "phone": "13900000000", "note": ""}]},
         {"id": "b8", "type": "money", "live": True, "title": "这个月"},
         {"id": "b9", "type": "links", "title": "链接", "items": [
             {"title": "新小区装修和搬家须知", "url": "https://mp.weixin.qq.com/s/move-demo"},
             {"title": "宽带移机办理", "url": "https://www.10086.cn/broadband"}]},
         {"id": "b10", "type": "text", "text": "## 搬家当天\n- 先搬**易碎品**，自己开车带\n- 冰箱提前 1 天断电\n- 抄好水电燃气表数"},
         {"id": "b11", "type": "notes", "title": "备注", "text": "旧房子钥匙 3 把，交房时一起给房东。"},
     ]},
    {"id": 4, "title": "朵朵上小学", "icon": "school", "description": "明年 9 月入学，3 月前备齐材料", "pinned": False,
     "updated_at": at(-2, 21, 30), "blocks": [
         {"id": "c1", "type": "checklist", "title": "入学材料", "items": [
             {"id": "j1", "text": "户口本复印件", "done": True},
             {"id": "j2", "text": "预防接种证查验", "done": False},
             {"id": "j3", "text": "体检表", "done": False},
             {"id": "j4", "text": "一寸照片 4 张", "done": False}]},
         {"id": "c2", "type": "dates", "live": True, "title": "快到的日子"},
         {"id": "c3", "type": "saved", "live": True, "title": "存下的文章", "tag": "上学"},
         {"id": "c4", "type": "docs", "live": True, "title": "相关文档", "keyword": "请假"},
         {"id": "c5", "type": "text", "text": "报名一般在 **4 月**，先在「一网通办」上填信息。"},
     ]},
]


def _space(sid):
    return next((x for x in SPACES if x["id"] == sid), None)


def space_block_out(b, host):
    b = dict(b)
    t = b["type"]
    if t == "countdown":
        b["date_text"] = due_text(b["date"])
        b["days_left"] = (datetime.strptime(b["date"], "%Y-%m-%d").date() - NOW.date()).days
    elif t == "list":
        b["items"] = sorted((dict({"shared": False, "by": None}, **i) for i in LIST_ITEMS if i["list"] == b["list"]),
                            key=lambda i: i["done"])
    elif t == "reminders":
        b["items"] = [r for r in REMINDERS if b.get("keyword", "") in r["title"] and r["status"] == "active"]
    elif t == "goal":
        g = _goal(b.get("goal_id"))
        b["goal"] = goal_out(g) if g else None
    elif t == "dates":
        b["items"] = [i for i in library_out(host)["upcoming_dates"]]
    elif t == "saved":
        b["items"] = [saved_out(x, host) for x in SAVED if b.get("tag") in x["tags"]]
    elif t == "docs":
        b["items"] = [doc_out(d) for d in DOCS if b.get("keyword", "") in d["title"]][:5]
    elif t == "money":
        total = next((x["amount"] for x in BUDGETS if x["category"] == "总"), None)
        b.update(month_total=_month_spent(), budget=total,
                 bills_due=[bill_out(x) for x in sorted(BILLS, key=lambda x: x["next_due"]) if bill_out(x)["days_left"] <= 14])
    return b


def space_out(sp, host, with_blocks=True):
    out = {k: v for k, v in sp.items() if k != "blocks"}
    out["block_count"] = len(sp["blocks"])
    if with_blocks:
        out["blocks"] = [space_block_out(b, host) for b in sp["blocks"]]
    return out


def lists_with_share():
    groups = {}
    for it in LIST_ITEMS:
        groups.setdefault(it["list"], []).append(dict({"shared": False, "by": None}, **it))
    return [{"name": n, "items": sorted(items, key=lambda i: i["done"])} for n, items in groups.items()]


ACTIONS.update({
    46: [{"type": "space_created", "space_id": 3}],
    48: [{"type": "bill_saved", "bill_id": 2}],
})
MESSAGES.extend([
    (45, "user", "帮我做一个搬家的看板，12 月 20 号搬", "mp", 0, 22, 8, None),
    (46, "assistant", "搭好了：倒计时、要办的事、搬家公司对比、联系人都在上面，「搬家要买的」清单也放进去了。钉在资料页最上面了。", "mp", 0, 22, 10, None),
    (47, "user", "视频会员每年 248，12 月续费", "mp", 0, 22, 15, None),
    (48, "assistant", "记下了，续费前 3 天提醒你。要是不怎么看了，到时候可以先取消自动续费。", "mp", 0, 22, 15, None),
])

# ---------- 第十一批：算一算、用浏览器看、自动化（聊天里的卡片） ----------

def _mortgage():
    P, r, n = 1_200_000, 0.031 / 12, 360
    m = P * r / (1 - (1 + r) ** -n)
    bal, years = P, []
    for y in range(30):
        pri = inte = 0.0
        for _ in range(12):
            i = bal * r
            inte += i
            pri += m - i
            bal -= m - i
        years.append((pri, inte))
    return m, years


_M, _YEARS = _mortgage()
_TOTAL_INT = _M * 360 - 1_200_000
_CROSS = next(i + 1 for i, (p_, i_) in enumerate(_YEARS) if p_ > i_)

MORTGAGE_CODE = """P = 1_200_000        # 贷款本金
r = 0.031 / 12       # 月利率
n = 30 * 12          # 一共还多少个月
m = P * r / (1 - (1 + r) ** -n)
print(f"月供 {m:,.1f} 元")

bal, rows = P, []
for year in range(1, 31):
    pri = inte = 0
    for _ in range(12):
        i = bal * r
        inte += i
        pri += m - i
        bal -= m - i
    rows.append((year, pri, inte))

total = m * n - P
print(f"30 年利息合计 {total:,.0f} 元（{total / 1e4:.1f} 万）")
for year, pri, inte in rows[::5]:
    print(f"第 {year} 年：本金 {pri:,.0f} / 利息 {inte:,.0f}")

import matplotlib.pyplot as plt
ys = [y for y, _, _ in rows]
plt.bar(ys, [p / 1e4 for _, p, _ in rows], label="本金")
plt.bar(ys, [i / 1e4 for _, _, i in rows],
        bottom=[p / 1e4 for _, p, _ in rows], label="利息")
plt.title("每年还款构成（万元）")
plt.legend()
plt.savefig("out/还款构成.png", dpi=200)"""


def _mortgage_stdout():
    lines = [f"月供 {_M:,.1f} 元", f"30 年利息合计 {_TOTAL_INT:,.0f} 元（{_TOTAL_INT / 1e4:.1f} 万）"]
    for y in range(0, 30, 3):
        p_, i_ = _YEARS[y]
        lines.append(f"第 {y + 1} 年：本金 {p_:,.0f} / 利息 {i_:,.0f}")
    lines.append(f"第 {_CROSS} 年起，每年还的本金超过利息")
    return "\n".join(lines)


def _chart_svg():
    w, h, left, top, bottom = 760, 470, 64, 70, 60
    plot_h = h - top - bottom
    peak = max(p_ + i_ for p_, i_ in _YEARS) / 1e4
    bw = (w - left - 24) / 30
    bars = []
    for k, (p_, i_) in enumerate(_YEARS):
        x = left + k * bw + 3
        ph, ih = p_ / 1e4 / peak * plot_h, i_ / 1e4 / peak * plot_h
        y0 = top + plot_h
        bars.append(f'<rect x="{x:.1f}" y="{y0 - ph:.1f}" width="{bw - 6:.1f}" height="{ph:.1f}" rx="3" fill="#E5673A"/>')
        bars.append(f'<rect x="{x:.1f}" y="{y0 - ph - ih:.1f}" width="{bw - 6:.1f}" height="{ih:.1f}" rx="3" fill="#F2C9A8"/>')
    ticks = []
    for v in range(0, int(peak) + 1, 2):
        y = top + plot_h - v / peak * plot_h
        ticks.append(f'<line x1="{left}" x2="{w - 16}" y1="{y:.1f}" y2="{y:.1f}" stroke="#1F1C18" stroke-opacity="0.07"/>')
        ticks.append(f'<text x="{left - 12}" y="{y + 7:.1f}" text-anchor="end" font-size="19" fill="#9C958A">{v}</text>')
    xl = "".join(f'<text x="{left + (y - 1) * bw + bw / 2:.1f}" y="{h - 26}" text-anchor="middle" font-size="19" fill="#9C958A">{y}</text>'
                 for y in (1, 5, 10, 15, 20, 25, 30))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" font-family="PingFang SC, sans-serif">'
            f'<rect width="{w}" height="{h}" fill="#FFFDF9"/>'
            f'<text x="{left - 40}" y="40" font-size="24" font-weight="600" fill="#1F1C18">每年还款构成（万元）</text>'
            f'<rect x="{w - 230}" y="22" width="18" height="18" rx="4" fill="#E5673A"/><text x="{w - 204}" y="38" font-size="19" fill="#6F695F">本金</text>'
            f'<rect x="{w - 130}" y="22" width="18" height="18" rx="4" fill="#F2C9A8"/><text x="{w - 104}" y="38" font-size="19" fill="#6F695F">利息</text>'
            + "".join(ticks) + "".join(bars) + xl +
            f'<text x="{w - 16}" y="{h - 4}" text-anchor="end" font-size="17" fill="#9C958A">第几年</text></svg>')


CHART_SVG = _chart_svg()

SHOT_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 390 844" width="780" height="1688" font-family="PingFang SC, sans-serif">
<rect width="390" height="844" fill="#FFFFFF"/>
<rect width="390" height="56" fill="#FFFFFF"/><rect y="56" width="390" height="1" fill="#E8E4DC"/>
<text x="20" y="35" font-size="17" font-weight="700" fill="#1F1C18">木几家居</text>
<g fill="none" stroke="#1F1C18" stroke-width="1.8"><circle cx="318" cy="28" r="8"/><path d="M324 34l6 6"/><path d="M350 22h20M350 28h20M350 34h20"/></g>
<rect x="0" y="57" width="390" height="300" fill="#F3EFE8"/>
<g transform="translate(95 92)">
<rect width="200" height="220" rx="4" fill="#FFFFFF" stroke="#D9D2C5" stroke-width="2"/>
<g fill="#D9D2C5"><rect x="0" y="53" width="200" height="4"/><rect x="0" y="108" width="200" height="4"/><rect x="0" y="163" width="200" height="4"/>
<rect x="48" y="0" width="4" height="220"/><rect x="98" y="0" width="4" height="220"/><rect x="148" y="0" width="4" height="220"/></g>
<rect x="10" y="12" width="9" height="38" fill="#E5673A"/><rect x="21" y="18" width="9" height="32" fill="#4F8FE8"/><rect x="32" y="10" width="8" height="40" fill="#E9A23B"/>
<rect x="112" y="70" width="28" height="35" rx="3" fill="#C8BFA9"/><circle cx="76" cy="138" r="14" fill="#4FA57A"/>
<rect x="160" y="125" width="9" height="36" fill="#7C83E8"/><rect x="171" y="131" width="9" height="30" fill="#C65F8C"/>
</g>
<g fill="#1F1C18" fill-opacity="0.25"><circle cx="183" cy="340" r="3.5"/><circle cx="195" cy="340" r="3.5" fill-opacity="0.7"/><circle cx="207" cy="340" r="3.5"/></g>
<text x="20" y="392" font-size="13" fill="#8A8377">书架 · 置物架</text>
<text x="20" y="420" font-size="20" font-weight="700" fill="#1F1C18">方格书架 4×4 格，白色</text>
<text x="20" y="444" font-size="13" fill="#8A8377">147 × 147 厘米 · 刨花板、纤维板</text>
<text x="20" y="490" font-size="30" font-weight="800" fill="#1F1C18">¥999</text>
<text x="104" y="490" font-size="15" fill="#9C958A" text-decoration="line-through">¥1,099</text>
<rect x="166" y="472" width="88" height="24" rx="12" fill="#FCE9DF"/><text x="210" y="489" text-anchor="middle" font-size="12" font-weight="600" fill="#B4471F">限时省 ¥100</text>
<rect x="20" y="518" width="350" height="1" fill="#EFEBE4"/>
<circle cx="30" cy="548" r="5" fill="#3F8F66"/><text x="44" y="553" font-size="14" fill="#1F1C18">宝山店有货 · 可当天提货</text>
<circle cx="30" cy="578" r="5" fill="#3F8F66"/><text x="44" y="583" font-size="14" fill="#1F1C18">送货上门 ¥99 起，3–5 天送到</text>
<rect x="20" y="608" width="350" height="1" fill="#EFEBE4"/>
<text x="20" y="640" font-size="15" font-weight="600" fill="#1F1C18">评价 4.8 · 2,316 条</text>
<text x="20" y="666" font-size="13" fill="#6F695F">“装好很稳，放书一点不晃，就是比较重。”</text>
<rect x="0" y="764" width="390" height="80" fill="#FFFFFF"/><rect y="764" width="390" height="1" fill="#E8E4DC"/>
<rect x="20" y="780" width="350" height="48" rx="24" fill="#1F1C18"/><text x="195" y="810" text-anchor="middle" font-size="16" font-weight="600" fill="#FFFFFF">加入购物车</text>
</svg>"""

AUTO_BILL = {
    "id": 3, "title": "招行账单来了就记下",
    "trigger": {"type": "email", "from": "招商银行", "subject": "账单"},
    "trigger_text": "收到「招商银行」发来、标题带「账单」的邮件",
    "action": "读出本期应还金额和最后还款日，记成固定支出，还款日前一天提醒我",
    "tools": ["bill_save", "create_reminder"], "tools_text": ["记固定支出", "设提醒"],
    "enabled": True, "feature": "money", "runs": 1,
    "last_run": {"at_text": "今天 22:40", "status": "done", "summary": "记下招行信用卡 3,241.5 元，12 月 8 日前还"},
    "next_text": "", "created_at": at(0, 22, 30),
}


def _code_action(ok=True):
    if not ok:
        return {"type": "code_ran", "title": "读一下这张表", "code": "import pandas as pd\ndf = pd.read_excel('in/账单.xlsx')\nprint(df.groupby('类别')['金额'].sum())",
                "ok": False, "stdout": "", "ms": 1320,
                "error": "Traceback (most recent call last):\n  File \"main.py\", line 3, in <module>\nKeyError: '类别'\n（表里没有「类别」这一列，列名是：日期、商户、金额）",
                "images": [], "files": []}
    return {"type": "code_ran", "title": "算房贷月供和还款构成", "code": MORTGAGE_CODE, "ok": True,
            "stdout": _mortgage_stdout(), "error": "", "ms": 840,
            "images": [{"id": 301, "kind": "image", "name": "还款构成.png", "size": 86000, "url": "{host}/mock/chart.svg"}],
            "files": [{"id": 302, "kind": "file", "name": "还款计划表.xlsx", "size": 24500, "url": "{host}/mock/plan.xlsx"}]}


BROWSE_ACTION = {"type": "browsed", "url": "https://www.mujijiaju.com/p/shelf-4x4-white", "title": "方格书架 4×4 格，白色 - 木几家居",
                 "site": "mujijiaju.com",
                 "screenshot": {"id": 303, "kind": "image", "name": "网页截图.png", "size": 210000, "url": "{host}/mock/shot.svg"},
                 "steps": ["打开 mujijiaju.com", "搜了「方格书架」", "点开 4×4 白色", "看了门店库存"]}

AUTO_RAN = {"type": "automation_ran", "automation": {"id": 3, "title": "招行账单来了就记下", "feature": "money"},
            "run": {"id": 21, "at": at(0, 22, 40), "at_text": "今天 22:40", "status": "done",
                    "trigger_text": "收到邮件：招商银行信用卡 11 月电子账单",
                    "summary": "本期应还 3,241.5 元，12 月 8 日前还。已记进固定支出，12 月 7 日 20:00 提醒你。",
                    "actions": [{"type": "bill_saved", "bill": {"id": 9, "name": "招行信用卡", "amount": 3241.5, "cycle_text": "每月 8 号"}},
                                {"type": "reminder_created", "reminder": {"id": 61, "title": "还招行信用卡", "note": "", "kind": "notify",
                                                                          "at": at(8, 20, 0), "repeat": None, "repeat_text": "",
                                                                          "next_fire_at": at(8, 20, 0), "require_confirm": True,
                                                                          "status": "active", "from_label": None}}]}}

ACTIONS.update({
    61: [_code_action()],
    63: [BROWSE_ACTION],
    65: [{"type": "automation_created", "automation": AUTO_BILL}],
    66: [AUTO_RAN,
         # 设好的提醒：小条上有「改时间」「撤销」；这条到点时服务号窗口已关、额度也不够，标「可能收不到」
         {"type": "reminder_created", "activity_id": 59, "reminder": {
             "id": 41, "title": "家长会出门", "note": "三楼礼堂", "kind": "notify", "at": at(5, 18, 30), "repeat": None,
             "repeat_text": "", "next_fire_at": at(5, 18, 30), "require_confirm": True, "status": "active",
             "from_label": None, "watch": None, "delivery": "none"}}],
})
MESSAGES.extend([
    (60, "user", "帮我算一下：房贷 120 万、30 年、利率 3.1%，月供多少？画个还款构成图", "mp", 0, 22, 20, None),
    (61, "assistant", f"月供大约 {_M:,.0f} 元，30 年利息一共 {_TOTAL_INT / 1e4:.1f} 万。前几年还的大多是利息，第 {_CROSS} 年起本金才超过利息。还款计划表也做好了。", "mp", 0, 22, 20, None),
    (62, "user", "上木几家居官网看看那款 4×4 的方格书架现在多少钱", "mp", 0, 22, 25, None),
    (63, "assistant", "官网现在卖 999 元，比原价便宜 100，活动到月底；宝山店有货，可以当天提。", "mp", 0, 22, 25, None),
    (64, "user", "以后收到招商银行的信用卡账单邮件，就帮我记成固定支出，还款日前一天提醒我", "mp", 0, 22, 30, None),
    (65, "assistant", "设好了：以后招行账单一到，我就读出金额和还款日，记进固定支出，提前一天提醒你。只会动这两样，别的只看不改。", "mp", 0, 22, 30, None),
    (66, "assistant", "招行的账单刚到，记好了。", "push", 0, 22, 40, None),
])


def _hostify(obj, host):
    """示例数据里的 {host} 换成预览服务的地址（图片、截图、文件链接）。"""
    if isinstance(obj, str):
        return obj.replace("{host}", host)
    if isinstance(obj, list):
        return [_hostify(x, host) for x in obj]
    if isinstance(obj, dict):
        return {k: _hostify(v, host) for k, v in obj.items()}
    return obj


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
        # 请求体只能读一次：_extra 先读了的话，后面的处理直接用读好的
        if hasattr(self, "_cached_body"):
            return self._cached_body
        n = int(self.headers.get("Content-Length") or 0)
        try:
            self._cached_body = json.loads(self.rfile.read(n) or b"{}") if n else {}
        except ValueError:
            self._cached_body = {}
        return self._cached_body

    def _extra(self, method):
        """mock_extra.py 里的接口优先（第十批起新接口的示例数据放那里，免得这个文件越来越长）。"""
        # 长连接上同一个处理器会接着处理下一个请求：先丢掉上一个请求读好的请求体
        self.__dict__.pop("_cached_body", None)
        try:
            import mock_extra
        except ImportError:
            return False
        path, _, query = self.path.partition("?")
        # 只有 JSON 请求体才先读（上传是 multipart，要留给 _upload 自己读）
        is_json = "json" in (self.headers.get("Content-Type") or "")
        body = self._body() if method in ("POST", "PATCH", "PUT") and is_json else {}
        out = mock_extra.handle(method, unquote(path), query, body)
        if out is None:
            return False
        if not is_json and method in ("POST", "PATCH", "PUT"):
            # 上传（multipart）由示例接口直接回了：把请求体读掉，长连接上下一个请求才对得上
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
        self._json(out)
        return True

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()

    def do_GET(self):
        if self._extra("GET"):
            return
        path, _, query = self.path.partition("?")
        if path in ("/", "/index.html"):
            return self._file(WEB / "index.html")
        if path == "/runtime.js":
            return self._file(WEB / "runtime.js")
        if path == "/__js":
            # 运行层启动时一次性预载全部 JS，require 才能同步取到
            files = sorted(str(f.relative_to(MP_ROOT)) for f in MP_ROOT.rglob("*.js") if "node_modules" not in f.parts)
            return self._json(files)
        if path.startswith("/static/"):  # 服务端自带的图：表情包、功能介绍
            root = (MP_ROOT.parent / "server" / "app" / "static").resolve()
            f = (root / path[len("/static/"):]).resolve()
            if root in f.parents and f.is_file():
                return self._file(f)
            return self._json({"detail": "not found"}, 404)
        if path.startswith("/mp/"):
            f = (MP_ROOT / path[4:]).resolve()
            if MP_ROOT in f.parents and f.is_file():
                return self._file(f)
            return self._json({"detail": "not found"}, 404)
        if path == "/api/me":
            ref = self.headers.get("Referer") or ""
            u = dict(USER, onboarded=False) if "onboarding=1" in ref else USER
            return self._json({"user": u, "config": CONFIG})
        if path == "/api/member":
            return self._json(MEMBER)
        if path == "/api/messages":
            ref = self.headers.get("Referer") or ""
            if "before_id" in query or "empty=1" in query or "empty=1" in ref:
                return self._json({"items": [], "has_more": False})
            host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
            return self._json({"items": [msg_out(m, host) for m in MESSAGES], "has_more": False})
        if path == "/api/lists":
            return self._json({"lists": lists_with_share()})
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
        if path == "/api/lists/day":
            day = (re.search(r"day=([0-9-]+)", query) or [None, ""])[1]
            return self._json({"day": day, "groups": [{"name": "工作", "items": [
                {"id": 9101, "content": "写比赛计划书", "done": False, "due_text": "明天"}]}]})
        if path == "/api/insights/heatmap":
            today = datetime.now(TZ).date()
            first = today.replace(day=1)
            nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
            days, d, i = [], first, 0
            while d < nxt:
                days.append({"day": d.isoformat(), "count": (i * 7) % 5 if d <= today else 0, "future": d > today})
                d += timedelta(days=1)
                i += 1
            prev = (first - timedelta(days=1)).replace(day=1)
            return self._json({"month": f"{first:%Y-%m}", "label": f"{first.year}年{first.month}月",
                               "first_weekday": first.weekday(), "days": days, "total": sum(x["count"] for x in days),
                               "max": 4, "active_days": sum(1 for x in days if x["count"]), "prev": f"{prev:%Y-%m}", "next": None})
        if path == "/api/referral":
            return self._json({"enabled": True, "code": "K7PX3M", "days": 7, "joined": 2, "rewarded": 1,
                               "earned_days": 7, "max_times": 20, "can_enter_code": True})
        if path == "/api/focus/current":
            return self._json({"session": None})
        if path == "/api/search":
            q = (parse_qs(query).get("q") or [""])[0]
            return self._json({"query": q, "groups": [
                {"source": "reminders", "label": "提醒", "items": [
                    {"title": "交房租", "snippet": "每月 5 日 10:00", "when": "12月5日 10:00", "ref": {"reminder_id": 12}}]},
                {"source": "memory", "label": "记忆", "items": [
                    {"title": "房租每月 3800，押一付三", "snippet": "房租每月 3800，押一付三，房东姓王", "when": "11月20日", "ref": {"memory_id": 3}}]},
                {"source": "docs", "label": "文档", "items": [
                    {"title": "租房合同要点", "snippet": "租期一年，到期前一个月说续不续；房租每月 5 日前转账……", "when": "11月18日", "ref": {"doc_id": 501}}]},
                {"source": "chat", "label": "聊天", "items": [
                    {"title": "你说", "snippet": "下个月房租要涨到 4000 了，帮我记一下", "when": "12月2日 21:14", "ref": {"message_id": 88}}]},
            ]})
        if path == "/api/board":
            pending = [o for o in OCCURRENCES.values() if o["status"] in ("sent", "pending")]
            recent = sorted((o for o in OCCURRENCES.values() if o["status"] not in ("sent", "pending")),
                            key=lambda o: o["scheduled_at"], reverse=True)
            upcoming = sorted((r for r in REMINDERS if r["status"] == "active"), key=lambda r: r["next_fire_at"])
            # 到点能不能送到（示例）：最后两条落在服务号窗口外、订阅额度也不够
            upcoming = [dict(r, delivery="none" if i >= len(upcoming) - 2 else "oa") for i, r in enumerate(upcoming)]
            return self._json({
                "proposals": [p for p in PROPOSALS.values() if p["status"] == "pending"],
                "pending": pending,
                "tasks": sorted(TASKS, key=lambda t: t["created_at"], reverse=True),
                "watches": [w for w in WATCHES if w["status"] == "active"],
                "upcoming": upcoming, "recent": recent, "usage": USAGE,
                "weather": {"city": "上海", "temp": 14, "text": "多云", "high": 16, "low": 9, "rain_chance": 20},
                "goals": sorted((goal_out(g, False) for g in GOALS if g["status"] == "active"),
                                key=lambda g: (g["next_step"] or {}).get("due") or "9999")[:5],
                "todo_week": [{"day": (datetime.now(TZ).date() + timedelta(days=i)).isoformat(), "count": [4, 1, 0, 2, 0, 0, 1][i]}
                              for i in range(7)],
                # 今天要做：按用户自己的分组（预览用的固定数据，勾选不回写）
                "todo": [
                    {"name": "工作", "items": [
                        {"id": 9001, "content": "去电信办两张电话卡 → 用备用机注册抖音、小红书 → 推广断联", "done": False, "due_text": "今天"},
                        {"id": 9002, "content": "八段锦 AI Coach 产品迭代（为了网络文化节素拓）", "done": False, "due_text": "今天"},
                        {"id": 9003, "content": "Personal Agent 产品迭代（为了收入）", "done": True, "due_text": "今天"}]},
                    {"name": "科研", "items": [
                        {"id": 9004, "content": "博士大论文第一章再读再改", "done": False, "due_text": "已过 1 天"}]},
                    {"name": "实习", "items": [
                        {"id": 9005, "content": "改进自我介绍 PPT", "done": False, "due_text": "今天"}]},
                ]})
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
        host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
        if path == "/mock/card.svg":
            return self._raw(CARD_SVG.encode(), "image/svg+xml")
        if path == "/mock/photo.svg":
            return self._raw(PHOTO_SVG.encode(), "image/svg+xml")
        if path == "/mock/chart.svg":
            return self._raw(CHART_SVG.encode(), "image/svg+xml")
        if path == "/mock/shot.svg":
            return self._raw(SHOT_SVG.encode(), "image/svg+xml")
        if path == "/api/library":
            return self._json(library_out(host))
        if path == "/api/saved":
            qs = parse_qs(query)
            q = unquote((qs.get("q") or [""])[0]).strip()
            kind = (qs.get("kind") or [""])[0]
            items = [x for x in SAVED if (not kind or x["kind"] == kind) and (
                not q or any(q in (x.get(f) or "") for f in ("title", "summary", "content", "source")) or q in x["tags"])]
            items.sort(key=lambda x: x["created_at"], reverse=True)
            return self._json({"items": [saved_out(x, host) for x in items]})
        m = re.fullmatch(r"/api/saved/(\d+)", path)
        if m:
            it = _saved(int(m.group(1)))
            return self._json(saved_out(it, host, True)) if it else self._json({"detail": "这条收藏找不到了"}, 404)
        if path == "/api/people":
            return self._json({"items": people_sorted()})
        m = re.fullmatch(r"/api/people/(\d+)", path)
        if m:
            p = _person(int(m.group(1)))
            return self._json(person_out(p)) if p else self._json({"detail": "找不到这个人"}, 404)
        if path == "/api/mail":
            return self._json({"account": MAIL["account"], "providers": MAIL_PROVIDERS})
        if path == "/api/spaces":
            items = sorted(SPACES, key=lambda x: (not x["pinned"], x["updated_at"]), reverse=False)
            items = sorted(items, key=lambda x: x["updated_at"], reverse=True)
            items = sorted(items, key=lambda x: not x["pinned"])
            return self._json({"items": [space_out(x, host, False) for x in items]})
        m = re.fullmatch(r"/api/spaces/(\d+)", path)
        if m:
            sp = _space(int(m.group(1)))
            return self._json(space_out(sp, host)) if sp else self._json({"detail": "这个页面找不到了"}, 404)
        if path == "/api/money":
            return self._json(money_out())
        if path == "/api/family":
            return self._json(FAMILY)
        if path == "/api/calendar":
            return self._json(CALENDAR if CALENDAR["enabled"] else {"enabled": False, "url": None, "webcal": None})
        if path == "/api/calendar/month":
            import calendar as _pycal
            qs = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            y = int((qs.get("year") or [NOW.year])[0])
            m = int((qs.get("month") or [NOW.month])[0])
            last_n = _pycal.monthrange(y, m)[1]
            today_s = NOW.date().isoformat()
            d_today = min(NOW.day, last_n)
            lunar_map = {}
            cn_days = ["初一","初二","初三","初四","初五","初六","初七","初八","初九","初十",
                       "十一","十二","十三","十四","十五","十六","十七","十八","十九","二十",
                       "廿一","廿二","廿三","廿四","廿五","廿六","廿七","廿八","廿九","三十"]
            for d in range(1, last_n + 1):
                k = f"{y:04d}-{m:02d}-{d:02d}"
                if m == 12 and d == 21:
                    lunar_map[k] = {"short": "冬至", "full": "农历十一月十三 · 冬至", "special": True}
                else:
                    sh = cn_days[(d + 4) % 30]
                    lunar_map[k] = {"short": "腊月" if sh == "初一" else sh, "full": "农历十一月" + sh, "special": False}
            days_map = {}
            def _put(dd, ev):
                if 1 <= dd <= last_n:
                    days_map.setdefault(f"{y:04d}-{m:02d}-{dd:02d}", []).append(ev)
            _put(d_today, {"id": "occ-88", "kind": "remind", "title": "交房租", "time": "20:00", "sub": "转给房东 3200", "status": "sent", "done": False, "url": "/pages/occurrence/index?id=88"})
            _put(d_today, {"id": "todo-1", "kind": "todo", "todo_id": 1, "title": "买牛奶和鸡蛋", "sub": "日用品", "done": False, "url": "/pages/records/index?tab=lists"})
            _put(d_today, {"id": "journal-1", "kind": "journal", "title": "当日日记", "sub": "和团队过完新版设计，晚上散步很放松。", "mood": 4, "url": "/pages/journal/index"})
            _put(min(d_today + 2, last_n), {"id": "person-1", "kind": "date", "title": "妈妈 · 生日", "sub": "农历十一月初八", "url": "/pages/people/index"})
            _put(min(d_today + 4, last_n), {"id": "bill-1", "kind": "bill", "title": "招商银行信用卡", "sub": "固定支出 ¥3241.5", "url": "/pages/money/index"})
            _put(min(d_today + 6, last_n), {"id": "goal-1", "kind": "goal", "title": "完成年终复盘初稿", "sub": "Q4 工作冲刺", "done": False, "url": "/pages/records/index?tab=goals"})
            _put(max(d_today - 3, 1), {"id": "occ-75", "kind": "remind", "title": "吃维生素", "time": "21:00", "sub": "", "status": "confirmed", "done": True, "url": ""})
            return self._json({
                "year": y, "month": m, "today": today_s,
                "lunar": lunar_map, "days": days_map,
                "calendar_sync": CALENDAR if CALENDAR["enabled"] else {"enabled": False, "url": None, "webcal": None},
            })
        return self._json({"detail": "not found"}, 404)

    def _raw(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self._extra("POST"):
            return
        path = self.path.partition("?")[0]
        body = self._body()
        if path == "/api/auth/login":
            return self._json({"token": "preview-token", "user": USER, "config": CONFIG})
        if path == "/api/focus":
            now = datetime.now(TZ)
            mins = int(body.get("minutes") or 25)
            return self._json({"id": 1, "item_id": body.get("item_id"), "title": body.get("title") or "专注一会儿",
                               "minutes": mins, "status": "running", "actual_min": 0,
                               "now_ms": int(now.timestamp() * 1000), "ends_at_ms": int(now.timestamp() * 1000) + mins * 60000})
        if re.fullmatch(r"/api/focus/\d+/finish", path):
            return self._json({"session": {"id": 1, "status": "done", "actual_min": 25}, "item": None})
        if path == "/api/people":
            name = (body.get("name") or "").strip()
            if not name:
                return self._json({"detail": "要有称呼"}, 400)
            now = datetime.now(TZ).isoformat(timespec="seconds")
            p = {"id": _new_id("person"), "name": name[:16], "relation": body.get("relation") or "",
                 "aliases": body.get("aliases") or [], "dates": body.get("dates") or [], "notes": body.get("notes") or [],
                 "last_contact_at": None, "contact_every_days": 0, "created_at": now, "updated_at": now}
            PEOPLE.append(p)
            return self._json(person_out(p))
        if path == "/api/mail":
            addr = (body.get("address") or "").strip()
            if not body.get("secret"):
                return self._json({"detail": "要填授权码"}, 400)
            if body.get("secret") == "wrong":
                return self._json({"detail": "登录没成功：授权码不对，或者邮箱还没开启 IMAP 服务"}, 400)
            domain = addr.split("@")[-1].lower()
            prov = next((x["name"] for x in MAIL_PROVIDERS if domain in x["domains"]), "邮箱")
            MAIL["account"] = {"address": addr, "provider": prov, "status": "ok", "last_error": "",
                               "last_checked_at": datetime.now(TZ).isoformat(timespec="seconds"),
                               "digest": True, "digest_time": "08:30", "can_send": bool(body.get("can_send"))}
            return self._json({"account": MAIL["account"]})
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
        if re.fullmatch(r"/api/goals/\d+/unstick", path):
            return self._json({"ok": True})
        m = re.fullmatch(r"/api/goals/(\d+)/steps", path)
        if m:
            g = _goal(int(m.group(1)))
            title = (body.get("title") or "").strip()
            if not g or not title:
                return self._json({"detail": "找不到这个目标" if not g else "这一步要写点什么"}, 404 if not g else 400)
            g["steps"].append(_step(_new_id("step"), title[:200], body.get("due")))
            g["updated_at"] = datetime.now(TZ).isoformat(timespec="seconds")
            return self._json(goal_out(g))
        host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
        m = re.fullmatch(r"/api/spaces/(\d+)/check", path)
        if m:
            sp = _space(int(m.group(1)))
            if not sp:
                return self._json({"detail": "这个页面找不到了"}, 404)
            for b in sp["blocks"]:
                if b["id"] == body.get("block_id"):
                    for it in b.get("items") or []:
                        if it["id"] == body.get("item_id"):
                            it["done"] = bool(body.get("done"))
            sp["updated_at"] = datetime.now(TZ).isoformat(timespec="seconds")
            return self._json(space_out(sp, host))
        if path == "/api/bills":
            b = {"id": _new_id("bill"), "name": body.get("name") or "固定支出", "amount": float(body.get("amount") or 0),
                 "category": body.get("category") or "其他", "cycle": body.get("cycle") or "monthly",
                 "next_due": body.get("next_due") or ymd(30), "auto_renew": bool(body.get("auto_renew")),
                 "remind_days_before": int(body.get("remind_days_before") or 0), "note": body.get("note") or ""}
            BILLS.append(b)
            return self._json(bill_out(b))
        m = re.fullmatch(r"/api/bills/(\d+)/paid", path)
        if m:
            b = next((x for x in BILLS if x["id"] == int(m.group(1))), None)
            if not b:
                return self._json({"detail": "找不到这笔固定支出"}, 404)
            d = datetime.strptime(b["next_due"], "%Y-%m-%d")
            if b["cycle"] == "yearly":
                d = d.replace(year=d.year + 1)
            elif b["cycle"] == "weekly":
                d = d + timedelta(days=7)
            else:
                d = d.replace(year=d.year + (d.month == 12), month=d.month % 12 + 1)
            b["next_due"] = d.strftime("%Y-%m-%d")
            if body.get("record_expense", True):
                EXPENSES.append({"id": _new_id("expense"), "amount": b["amount"], "category": b["category"],
                                 "note": b["name"], "spent_at": datetime.now(TZ).isoformat(timespec="seconds")})
            return self._json(bill_out(b))
        if path == "/api/family":
            FAMILY["family"] = {"id": 3, "name": (body.get("name") or "我们家")[:16],
                                "members": [{"user_id": 1, "label": "我", "is_me": True, "role": "owner"}],
                                "lists": [], "invite_token": "fam-new"}
            return self._json(FAMILY)
        if path == "/api/family/join":
            f = FAMILY["family"] or {"id": 2, "name": "我们家", "members": [], "lists": ["家庭购物"], "invite_token": None}
            return self._json({"family": dict(f, invite_token=None)})
        if path == "/api/family/lists":
            f = FAMILY["family"]
            if not f:
                return self._json({"detail": "还没有家庭"}, 400)
            name = (body.get("name") or "").strip()
            if name and name not in f["lists"]:
                f["lists"].append(name)
                for it in LIST_ITEMS:
                    if it["list"] == name:
                        it["shared"] = True
            return self._json(FAMILY)
        if path == "/api/family/invite":
            f = FAMILY["family"]
            if f:
                f["invite_token"] = "fam-" + str(_new_id("bill"))
            return self._json({"token": f and f["invite_token"], "family": f})
        if path == "/api/calendar":
            CALENDAR.update(enabled=True, url=f"https://api.example.com/cal/u1-{_new_id('bill'):x}a9.ics")
            CALENDAR["webcal"] = CALENDAR["url"].replace("https://", "webcal://")
            return self._json(CALENDAR)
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
               "size": max(0, n - 300), "url": host + "/mp/assets/avatars/shiba.png" if is_image else ""}
        return self._json({"attachment": att})

    def do_PATCH(self):
        if self._extra("PATCH"):
            return
        path = self.path.partition("?")[0]
        body = self._body()
        m = re.fullmatch(r"/api/people/(\d+)", path)
        if m:
            p = _person(int(m.group(1)))
            if not p:
                return self._json({"detail": "找不到这个人"}, 404)
            for k in ("name", "relation", "aliases", "dates", "notes", "contact_every_days"):
                if k in body:
                    p[k] = body[k]
            if body.get("contacted"):
                p["last_contact_at"] = datetime.now(TZ).isoformat(timespec="seconds")
            p["updated_at"] = datetime.now(TZ).isoformat(timespec="seconds")
            return self._json(person_out(p))
        m = re.fullmatch(r"/api/saved/(\d+)", path)
        if m:
            it = _saved(int(m.group(1)))
            if not it:
                return self._json({"detail": "这条收藏找不到了"}, 404)
            for k in ("title", "note", "tags"):
                if k in body:
                    it[k] = body[k]
            host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
            return self._json(saved_out(it, host, True))
        host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
        m = re.fullmatch(r"/api/spaces/(\d+)/blocks/(\w+)", path)
        if m:
            sp = _space(int(m.group(1)))
            blk = sp and next((b for b in sp["blocks"] if b["id"] == m.group(2)), None)
            if not blk:
                return self._json({"detail": "找不到这一块"}, 404)
            blk["text"] = body.get("text") or ""
            return self._json(space_out(sp, host))
        m = re.fullmatch(r"/api/spaces/(\d+)", path)
        if m:
            sp = _space(int(m.group(1)))
            if not sp:
                return self._json({"detail": "这个页面找不到了"}, 404)
            for k in ("title", "pinned", "icon", "description"):
                if k in body:
                    sp[k] = body[k]
            return self._json(space_out(sp, host))
        m = re.fullmatch(r"/api/bills/(\d+)", path)
        if m:
            b = next((x for x in BILLS if x["id"] == int(m.group(1))), None)
            if not b:
                return self._json({"detail": "找不到这笔固定支出"}, 404)
            for k in ("name", "amount", "category", "cycle", "next_due", "auto_renew", "remind_days_before", "note"):
                if k in body:
                    b[k] = body[k]
            return self._json(bill_out(b))
        if path == "/api/family/me":
            f = FAMILY["family"]
            if not f:
                return self._json({"detail": "还没有家庭"}, 400)
            for mem in f["members"]:
                if mem["is_me"]:
                    mem["label"] = (body.get("label") or "我")[:8]
            return self._json(FAMILY)
        if path == "/api/mail":
            acc = MAIL["account"]
            if not acc:
                return self._json({"detail": "还没连邮箱"}, 404)
            for k in ("digest", "digest_time", "can_send"):
                if k in body:
                    acc[k] = body[k]
            return self._json({"account": acc})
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
                  "agent_name", "agent_style", "user_title", "avatar", "onboarded", "proactive", "quiet_start", "quiet_end"):
            if k in body:
                USER[k] = body[k]
        return self._json({"user": USER, "config": CONFIG})

    def do_PUT(self):
        if self._extra("PUT"):
            return
        path = self.path.partition("?")[0]
        body = self._body()
        if path == "/api/budgets":
            cat = body.get("category") or "总"
            amount = float(body.get("amount") or 0)
            BUDGETS[:] = [b for b in BUDGETS if b["category"] != cat]
            if amount > 0:
                BUDGETS.append({"category": cat, "amount": amount})
                BUDGETS.sort(key=lambda b: b["category"] != "总")
            return self._json({"budgets": money_out()["budgets"]})
        return self._json({"detail": "not found"}, 404)

    def do_DELETE(self):
        if self._extra("DELETE"):
            return
        path = unquote(self.path.partition("?")[0])
        if path == "/api/mail":
            MAIL["account"] = None
            return self._json({"ok": True})
        m = re.fullmatch(r"/api/spaces/(\d+)", path)
        if m:
            SPACES[:] = [x for x in SPACES if x["id"] != int(m.group(1))]
            return self._json({"ok": True})
        m = re.fullmatch(r"/api/bills/(\d+)", path)
        if m:
            BILLS[:] = [x for x in BILLS if x["id"] != int(m.group(1))]
            return self._json({"ok": True})
        if path == "/api/family/me":
            FAMILY["family"] = None
            for it in LIST_ITEMS:
                it.pop("shared", None)
            return self._json({"ok": True})
        m = re.fullmatch(r"/api/family/lists/(.+)", path)
        if m:
            f = FAMILY["family"]
            if f:
                f["lists"] = [n for n in f["lists"] if n != m.group(1)]
                for it in LIST_ITEMS:
                    if it["list"] == m.group(1):
                        it["shared"] = False
            return self._json(FAMILY)
        if path == "/api/calendar":
            CALENDAR.update(enabled=False)
            return self._json({"ok": True})
        for pattern, store in ((r"/api/saved/(\d+)", SAVED), (r"/api/people/(\d+)", PEOPLE)):
            m = re.fullmatch(pattern, path)
            if m:
                store[:] = [x for x in store if x["id"] != int(m.group(1))]
                return self._json({"ok": True})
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
        elif "回想" in text or "上次" in text:
            # 第十四批：回答参考了哪些关于你的记忆（回答下面一行小字）
            send("status", {"text": "正在回想…"})
            time.sleep(0.5)
            send("action", {"type": "memories_used", "items": [
                {"id": 6, "content": "咖啡只喝美式，不加糖"},
                {"id": 11, "content": "上周五和王总在静安的「山茶」吃过饭，觉得安静、适合谈事"}]})
            reply = "上次你说的是静安那家「山茶」，和王总吃过，你觉得安静、适合谈事。要我帮你订明晚的位子吗？"
        elif "打车" in text:
            send("status", {"text": "正在准备按钮…"})
            time.sleep(0.4)
            send("action", {"type": "handoff", "kind": "mini_program", "label": "打车去虹桥火车站", "app_id": "wx0000000000000000",
                            "path": "", "name": "滴滴出行", "text": "虹桥火车站", "phone": "", "address": "", "lat": None, "lon": None})
            reply = "高铁 15:30 开，现在出发时间正好。点下面打开滴滴，目的地已经帮你复制了。"
        elif "体检" in text:
            send("status", {"text": "正在读体检单…"})
            time.sleep(0.8)
            send("action", {"type": "lab_report_saved", "report": {
                "id": 5, "title": "2026 年度体检", "date": "2026-11-20", "attachment": None, "abnormal_count": 2,
                "summary": "两项偏高：总胆固醇 5.8（参考 3.1–5.7）、甘油三酯 1.9（参考 <1.7）。一般和饮食油脂多、运动少有关，"
                           "建议少吃油炸和甜食、每周运动三次，三个月后复查血脂。这只是参考，具体请问医生。",
                "created_at": NOW.isoformat()}})
            reply = "体检单存好了。两项偏高：总胆固醇和甘油三酯，都只高一点。三个月后复查一次血脂，平时少吃油炸。"
        elif "午饭" in text:
            send("action", {"type": "meal_logged", "meal": {
                "id": 9, "meal": "lunch", "meal_text": "午饭", "kcal": 760, "attachment": None, "eaten_text": "今天 12:10",
                "items": [{"name": "牛肉面", "amount": "一大碗", "kcal": 550}, {"name": "卤蛋", "amount": "1 个", "kcal": 80},
                          {"name": "冰红茶", "amount": "一瓶", "kcal": 130}]}})
            send("action", {"type": "health_logged", "metric": {
                "id": 31, "kind": "weight", "name": "体重", "value": 62.4, "value2": None, "unit": "kg", "text": "62.4 kg",
                "measured_at": NOW.isoformat(), "measured_text": "今天 07:30", "note": ""}})
            reply = "记下了，这顿大约 760 千卡，冰红茶占了 130。今天体重也记上了。"
        elif "打电话" in text:
            send("status", {"text": "正在想想 TA…"})
            time.sleep(0.5)
            send("action", {"type": "handoff", "kind": "call", "label": "给妈妈打电话", "phone": "13800001234",
                            "name": "妈妈", "address": "", "lat": None, "lon": None, "text": ""})
            reply = "妈妈的手机号记着呢，点一下就拨。她这周膝盖不太舒服，可以顺便问问。"
        elif "导航" in text:
            send("status", {"text": "正在找地方…"})
            time.sleep(0.5)
            send("action", {"type": "handoff", "kind": "navigate", "label": "去宝山店看书架", "name": "木几家居 宝山店",
                            "address": "上海市宝山区共康路 588 号 2 楼", "lat": 31.32, "lon": 121.45, "phone": "", "text": ""})
            send("action", {"type": "handoff", "kind": "copy", "label": "门店取货码", "text": "MJ-2611-0928",
                            "phone": "", "name": "", "address": "", "lat": None, "lon": None})
            reply = "宝山店今天开到晚上 9 点，开车大概 25 分钟。取货码也放下面了。"
        elif "存号码" in text or "通讯录" in text:
            send("action", {"type": "handoff", "kind": "contact", "label": "把装修师傅存进通讯录", "name": "李师傅（木工）",
                            "phone": "13912345678", "address": "", "lat": None, "lon": None, "text": ""})
            reply = "李师傅的号码在下面，点一下就存进手机通讯录。"
        elif "关注" in text:
            send("status", {"text": "正在记下…"})
            time.sleep(0.4)
            send("action", {"type": "topic_followed", "topic": {"id": 9, "title": "AI 圈新闻", "query": "人工智能 大模型 最新进展",
                                                                "enabled": True, "latest": None, "created_at": NOW.isoformat()}})
            reply = "好，每天早上我查一次 AI 圈的新闻，挑两三条放进早报的「你关注的」。"
        elif "日记" in text:
            send("action", {"type": "journal_saved", "created": True, "entry": {
                "id": 7, "day": NOW.strftime("%Y-%m-%d"), "day_text": f"{NOW.month}月{NOW.day}日", "mood": 4,
                "text": "和妈妈视频了半小时；晚上跑了 5 公里。", "highlights": ["和妈妈视频", "跑了 5 公里"],
                "source": "chat", "updated_at": NOW.isoformat()}})
            reply = "记下了：今天心情不错，和妈妈视频、跑了 5 公里。早点休息。"
        elif "自动化" in text or "以后收到" in text:
            send("status", {"text": "正在设自动化…"})
            time.sleep(0.6)
            send("action", {"type": "automation_created", "automation": dict(AUTO_BILL, runs=0, last_run=None)})
            reply = "设好了：以后招行账单一到，我就读出金额和还款日，记进固定支出，提前一天提醒你。"
        elif "报错" in text:
            send("status", {"text": "正在算…"})
            time.sleep(0.6)
            send("action", _code_action(ok=False))
            reply = "表里没有「类别」这一列，我按商户归一下类再算，好吗？"
        elif "算" in text and "预算" not in text:
            send("status", {"text": "正在算…"})
            time.sleep(0.8)
            host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
            send("action", _hostify(_code_action(), host))
            reply = f"月供大约 {_M:,.0f} 元，30 年利息一共 {_TOTAL_INT / 1e4:.1f} 万。"
        elif "网页" in text or "官网" in text or "打开" in text:
            send("status", {"text": "正在用浏览器看…"})
            time.sleep(0.8)
            host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
            send("action", _hostify(BROWSE_ACTION, host))
            reply = "官网现在卖 999 元，比原价便宜 100；宝山店有货。"
        elif "贺卡" in text:
            send("status", {"text": "正在画…"})
            time.sleep(0.8)
            host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
            att = dict(CARD_ATTACHMENT, id=_new_id("att"), url=CARD_ATTACHMENT["url"].replace("{host}", host))
            send("action", {"type": "image_created", "attachment": att, "prompt": "暖色、手绘风的生日贺卡，写「妈妈生日快乐」"})
            reply = "做好了，点开大图长按就能转发给妈妈。想换个风格或改字跟我说。"
        elif "页面" in text or "看板" in text:
            send("status", {"text": "正在搭页面…"})
            time.sleep(0.8)
            host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
            send("action", {"type": "space_created", "space": space_out(SPACES[0], host, False)})
            reply = "搭好了：倒计时、要办的事、搬家公司对比、联系人都在上面，「搬家要买的」清单也放进去了。"
        elif "预算" in text:
            send("status", {"text": "正在记…"})
            time.sleep(0.3)
            BUDGETS[:] = [b for b in BUDGETS if b["category"] != "餐饮"] + [{"category": "餐饮", "amount": 2000}]
            b = next(x for x in money_out()["budgets"] if x["category"] == "餐饮")
            send("action", {"type": "budget_set", "budget": b})
            reply = f"好，餐饮每月 2000。这个月已经花了 {b['spent']:.0f}，用了 {b['pct']}%，花到八成我提醒你。"
        elif "房租" in text or "会员" in text:
            send("status", {"text": "正在记…"})
            time.sleep(0.3)
            b = BILLS[0] if "房租" in text else BILLS[1]
            send("action", {"type": "bill_saved", "bill": bill_out(b)})
            reply = "记下了，到期前提醒你。所有固定支出在「资料 → 钱」里。"
        elif "邮件" in text or "邮箱" in text or "账单" in text:
            send("status", {"text": "正在翻邮箱…"})
            time.sleep(0.6)
            send("action", {"type": "email_found", "query": "这个月的账单", "emails": EMAILS})
            reply = "找到 3 封。最急的是招行信用卡，12 月 8 日前要还 3,215.40 元，要我 12 月 6 日提醒你吗？"
        elif "生日" in text:
            send("status", {"text": "正在记…"})
            time.sleep(0.4)
            mom = _person(5)
            if mom and "膝盖不好，不爱爬楼" not in mom["notes"]:
                mom["notes"].append("膝盖不好，不爱爬楼")
            send("action", {"type": "person_saved", "person": person_out(mom), "created": False,
                            "changes": ["生日 " + person_out(mom)["dates"][0]["date_text"], "膝盖不好"]})
            reply = "记在妈妈名下了。生日前一周我提醒你，到时候帮你想想送什么。"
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
        elif "存" in text:
            send("status", {"text": "正在存…"})
            time.sleep(0.6)
            host = "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}")
            now = datetime.now(TZ).isoformat(timespec="seconds")
            base = SAVED[1] if attachment_ids else SAVED[0]
            it = dict(base, id=_new_id("saved"), created_at=now)
            SAVED.insert(0, it)
            send("action", {"type": "item_saved", "item": saved_out(it, host)})
            reply = "存好了。以后问我「" + (it["tags"][0] if it["tags"] else it["title"][:6]) + "」相关的就能找到。"
        elif "请假" in text or "写" in text:
            send("status", {"text": "正在写…"})
            time.sleep(0.6)
            now = datetime.now(TZ).isoformat(timespec="seconds")
            d = dict(DOCS[0], id=_new_id("doc"), created_at=now, updated_at=now)
            DOCS.append(d)
            send("action", {"type": "doc_saved", "doc": doc_out(d), "updated": False})
            reply = "写好了，你看下，要改哪里直接说。"
        elif "链接" in text or "http" in text:
            send("status", {"text": "正在读网页…"})
            time.sleep(0.6)
            send("action", {"type": "read", "url": "https://mp.weixin.qq.com/s/sleep-melatonin",
                            "title": "睡不好的人，先别急着吃褪黑素", "site": "丁香医生",
                            "image": "http://" + (self.headers.get("Host") or f"127.0.0.1:{PORT}") + "/mock/card.svg"})
            reply = "读完了，三个要点：褪黑素主要对倒时差有用；先固定起床时间；睡前 1 小时放下手机。要存进收藏吗？"
        elif "搜" in text or "查一下" in text:
            send("status", {"text": "正在搜索：东京 12 月…"})
            time.sleep(0.5)
            send("action", {"type": "searched", "query": "东京 12 月下旬 天气 穿衣", "results": [
                {"title": "东京 12 月天气与穿衣指南", "url": "https://www.jnto.org.cn/weather", "site": "jnto.org.cn"},
                {"title": "12 月去东京穿什么？", "url": "https://www.mafengwo.cn/tokyo-dec", "site": "mafengwo.cn"},
                {"title": "東京の12月の気温", "url": "https://tenki.jp/tokyo", "site": "tenki.jp"}]})
            send("status", {"text": "正在搜索：东京 圣诞 灯光…"})
            time.sleep(0.4)
            send("action", {"type": "searched", "query": "东京 圣诞 灯光 2026", "results": [
                {"title": "2026 东京圣诞灯光秀合集", "url": "https://www.timeout.jp/tokyo/xmas", "site": "timeout.jp"}]})
            send("status", {"text": "正在读网页…"})
            time.sleep(0.4)
            send("action", {"type": "read", "url": "https://www.jnto.org.cn/weather", "title": "东京 12 月天气与穿衣指南",
                            "site": "jnto.org.cn", "image": ""})
            reply = "12 月下旬东京白天 9–13°C，早晚 3–5°C，基本不下雨。薄羽绒或厚大衣加毛衣就够；六本木和丸之内的灯光到 12 月 25 日。"
        elif "天气" in text:
            send("status", {"text": "正在查天气…"})
            time.sleep(0.6)
            send("action", {"type": "weather", "weather": {
                "city": "上海", "temp": 14, "text": "多云转小雨", "icon": "partly", "high": 16, "low": 9, "rain_chance": 60,
                "days": [{"date": ymd(0), "label": "今天", "text": "多云转小雨", "icon": "partly", "high": 16, "low": 9, "rain_chance": 60},
                         {"date": ymd(1), "label": "明天", "text": "小雨", "icon": "rain", "high": 13, "low": 8, "rain_chance": 80},
                         {"date": ymd(2), "label": "后天", "text": "晴", "icon": "sun", "high": 15, "low": 7, "rain_chance": 0}]}})
            reply = "今晚开始下雨，明天小雨 8–13°C，早上出门记得带伞；后天转晴。"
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
