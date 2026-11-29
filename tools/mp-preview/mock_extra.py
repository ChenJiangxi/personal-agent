"""预览用的示例数据（第十批起）：serve.py 先问这里，返回 None 就交给 serve.py 自己处理。

handle(method, path, query, body) -> dict | None
"""


def handle(method, path, query, body):
    import mock_b14a  # 第十四批 A：「它了解的你」的来源、范围、收起来的；录音纪要（在 mock_b14a.py）
    out = mock_b14a.handle(method, path, query, body)
    if out is not None:
        return out
    import mock_b14b  # 第十四批 B：健康、体检报告、导入账单、网页有变化的自动化（在 mock_b14b.py）
    out = mock_b14b.handle(method, path, query, body)
    if out is not None:
        return out
    import mock_b12a  # 第十二批 A：微信运动、日记、回顾里的步数和心情
    out = mock_b12a.handle(method, path, query, body)
    if out is not None:
        return out
    import mock_arch  # 第十一批：它会做的事、自动化、分头查的任务（在 mock_arch.py）
    out = mock_arch.handle(method, path, query, body)
    if out is not None:
        return out
    import mock_b12b  # 第十二批 B：关注的话题、导出注销、人的电话地址、早报的「你关注的」（在 mock_b12b.py）
    out = mock_b12b.handle(method, path, query, body)
    if out is not None:
        return out
    # 上半部分 _briefing_ideas（早报、它想到的），下半部分 _tasks_insights（办事过程、回顾）
    for name in ("_briefing_ideas", "_tasks_insights"):
        fn = globals().get(name)
        if fn:
            out = fn(method, path, query, body)
            if out is not None:
                return out
    return None


# ======================================================================
# 上半部分：早报（GET /api/briefing/today、POST read）、它想到的（/api/ideas…）
# ======================================================================

import datetime as _bi_dt


def _bi_main():
    import __main__
    return __main__


_BI = {"read": False, "refreshed": 0}
_IDEA_POOL = [
    {"id": 61, "title": "帮妈妈挑生日礼物", "why": "妈妈生日还有 5 天，她膝盖不好、喜欢喝普洱",
     "feature": "people", "kind": "chat",
     "chat_text": "妈妈生日快到了，她膝盖不好、喜欢喝普洱，帮我挑 3 个 500 元以内的礼物"},
    {"id": 62, "title": "把 N2 词汇拆成每天 50 个", "why": "考试还有 8 天，词汇比计划晚了一天",
     "feature": "goals", "kind": "chat",
     "chat_text": "N2 还有 8 天，帮我把剩下 800 个词汇排成每天的计划，每天早上提醒我"},
    {"id": 63, "title": "比一比宽带续费哪家便宜", "why": "宽带 12 月 15 日自动续费，每月 199 元",
     "feature": "money", "kind": "task",
     "task_goal": "比较一下上海电信、联通、移动 500M 宽带的续费价格和优惠"},
    {"id": 64, "title": "整理搬家要通知的人和地址", "why": "12 月 20 日搬家，快递、银行、单位地址都要改",
     "feature": "spaces", "kind": "chat",
     "chat_text": "12 月 20 日搬家，帮我列一下要改地址的地方，加到搬家页面的待办里"},
    {"id": 65, "title": "给小林的方案约个跟进", "why": "你说今晚发方案给小林，还没听到回音",
     "feature": "docs", "kind": "chat",
     "chat_text": "方案发给小林了，后天下午帮我问问他看了没有"},
]
_IDEAS = [dict(x, status="new") for x in _IDEA_POOL[:3]]


def _bi_now():
    m = _bi_main()
    return getattr(m, "NOW", None) or _bi_dt.datetime.now()


def _idea_out(x):
    return {k: x[k] for k in ("id", "title", "why", "feature", "kind")} | {"created_at": _bi_now().isoformat(timespec="seconds")}


def _open_ideas():
    return [_idea_out(x) for x in _IDEAS if x["status"] == "new"]


def _hello(h):
    if 5 <= h < 11:
        return "早上好"
    if 11 <= h < 13:
        return "中午好"
    if 13 <= h < 17:
        return "下午好"
    if 17 <= h < 21:
        return "晚上好"
    return "夜深了"


def _briefing():
    m = _bi_main()
    now = _bi_now()
    week = "一二三四五六日"[now.weekday()]
    weather = {"city": "上海", "temp": 14, "text": "多云转小雨", "icon": "partly", "high": 16, "low": 9,
               "rain_chance": 60,
               "days": [{"date": now.strftime("%Y-%m-%d"), "label": "今天", "text": "多云转小雨", "icon": "partly",
                         "high": 16, "low": 9, "rain_chance": 60},
                        {"date": "", "label": "明天", "text": "小雨", "icon": "rain", "high": 13, "low": 8,
                         "rain_chance": 80},
                        {"date": "", "label": "后天", "text": "晴", "icon": "sun", "high": 15, "low": 7,
                         "rain_chance": 0}]}
    slides = [{"type": "cover", "hello": _hello(now.hour), "date_text": f"{now.month}月{now.day}日 周{week}",
               "weather": weather}]
    slides.append({"type": "schedule", "title": "今天的安排", "items": [
        {"time": "08:55", "title": "上班打卡", "kind": "notify"},
        {"time": "12:30", "title": "问小林方案看了没", "kind": "followup"},
        {"time": "20:00", "title": "交房租（转给房东 3200）", "kind": "notify"},
        {"time": "21:00", "title": "读书 20 分钟", "kind": "habit"},
        {"time": "22:20", "title": "把方案发给小林", "kind": "followup"},
        {"time": "23:00", "title": "不喝含糖饮料打卡", "kind": "habit"}]})
    dates = []
    try:
        for o in m.people_sorted():
            n = o.get("next_date")
            if n and n.get("days_left") is not None and n["days_left"] <= 30:
                dates.append({"person_id": o["id"], "name": o["name"], "label": n["label"],
                              "days_left": n["days_left"], "next_text": n["next_text"], "lunar": n["lunar"]})
    except Exception:  # noqa: BLE001
        dates = [{"person_id": 5, "name": "妈妈", "label": "生日", "days_left": 5, "next_text": "12月4日（周五）",
                  "lunar": True}]
    if dates:
        slides.append({"type": "dates", "title": "快到的日子", "items": dates[:4]})
    try:
        mo = m.money_out()
        total = next((b for b in mo["budgets"] if b["category"] == "总"), None)
        slides.append({"type": "money", "title": "钱", "month_total": mo["total_spent"],
                       "budget": total["amount"] if total else None,
                       "bills_due": [b for b in mo["bills"] if b["days_left"] <= 14]})
    except Exception:  # noqa: BLE001
        pass
    goals = []
    try:
        for g in m.GOALS:
            if g.get("status") != "active":
                continue
            o = m.goal_out(g, False)
            n = o.get("next_step")
            if n:
                goals.append({"goal_id": g["id"], "goal": g["title"], "step": n["title"],
                              "due_text": ("已过 " if n.get("overdue") else "") + (n.get("due_text") or "这周"),
                              "overdue": bool(n.get("overdue"))})
    except Exception:  # noqa: BLE001
        pass
    if goals:
        slides.append({"type": "goals", "title": "今天推进一步", "items": goals[:3]})
    ideas = _open_ideas()
    if ideas:
        slides.append({"type": "ideas", "title": "它想到的", "items": ideas})
    intro = "今天 6 件事，晚上可能下雨记得带伞。妈妈生日还有 5 天，要不要我先帮你挑礼物？"
    return {"day": now.strftime("%Y-%m-%d"), "intro": intro, "slides": slides, "read": _BI["read"]}


_IDEA_TASKS = {}  # 点子放到后台办的任务：id → (开始时间, 目标)


def _idea_task(tid):
    """「它想到的」放到后台的任务：按开始后过了多久，一步步多出来，演示过程页。"""
    started, goal = _IDEA_TASKS[tid]
    secs = (_bi_dt.datetime.now() - started).total_seconds()
    plan = [("think", "拆成几件事：三家运营商、500M、续费价和新装优惠", ""),
            ("search", "搜索：上海电信 500M 宽带 续费 价格", "找到 6 条结果"),
            ("read", "读网页：上海电信宽带资费", "sh.189.cn"),
            ("search", "搜索：上海联通 移动 500M 宽带 优惠 2026", "找到 5 条结果"),
            ("read", "读网页：上海移动宽带套餐", "sh.10086.cn"),
            ("write", "整理成对比表", "")]
    shown = min(len(plan), 1 + int(secs // 6))
    steps = [{"at": (started + _bi_dt.timedelta(seconds=i * 6)).isoformat(timespec="seconds"), "kind": k,
              "label": label, "detail": d} for i, (k, label, d) in enumerate(plan[:shown])]
    sources = [{"title": "上海电信宽带资费一览", "url": "https://sh.189.cn/broadband", "site": "sh.189.cn"},
               {"title": "上海移动 500M 宽带套餐", "url": "https://sh.10086.cn/kd", "site": "sh.10086.cn"}][:max(0, shown - 2)]
    done = shown == len(plan) and secs > 40
    return {"id": tid, "goal": goal, "status": "done" if done else "running",
            "progress": "办完了" if done else f"第 {shown} 步：{plan[shown - 1][1][:16]}",
            "result": "电信 500M 续费 199/月，移动新装首年 129/月（含宽带电视），联通 169/月。想省钱可以换移动，记得算上安装费 100 元。" if done else "",
            "created_at": started.isoformat(timespec="seconds"), "finished_at": None, "doc_id": None,
            "steps": steps, "sources": sources, "elapsed_text": f"{int(secs // 60)} 分 {int(secs % 60)} 秒"}


def _briefing_ideas(method, path, query, body):
    import re
    tm = re.fullmatch(r"/api/tasks/(\d+)", path)
    if tm and method == "GET" and int(tm.group(1)) in _IDEA_TASKS:
        return _idea_task(int(tm.group(1)))
    if path == "/api/briefing/today" and method == "GET":
        return {"briefing": _briefing()}
    if path == "/api/briefing/today/read" and method == "POST":
        _BI["read"] = True
        return {"ok": True}
    if path == "/api/ideas" and method == "GET":
        return {"items": _open_ideas()}
    if path == "/api/ideas/refresh" and method == "POST":
        # 换一批：把还没处理的收起来，从池子里补新的
        for x in _IDEAS:
            if x["status"] == "new":
                x["status"] = "expired"
        used = {x["id"] for x in _IDEAS}
        fresh = [dict(x, status="new") for x in _IDEA_POOL if x["id"] not in used][:3]
        if not fresh:
            _IDEAS.clear()
            fresh = [dict(x, status="new") for x in _IDEA_POOL[:3]]
        _IDEAS.extend(fresh)
        return {"items": _open_ideas()}
    mm = _bi_re_idea(path)
    if mm and method == "POST":
        iid, act = int(mm[0]), mm[1]
        idea = next((x for x in _IDEAS if x["id"] == iid), None)
        if idea is None:
            return {"ok": True}
        if act == "dismiss":
            idea["status"] = "dismissed"
            return {"ok": True}
        idea["status"] = "accepted"
        if idea["kind"] == "task":
            m = _bi_main()
            now = _bi_now()
            tasks = getattr(m, "TASKS", None)
            t = {"id": 90 + iid, "goal": idea["task_goal"], "status": "running", "progress": "第 1 步：正在搜索…",
                 "result": "", "created_at": now.isoformat(timespec="seconds"), "finished_at": None, "doc_id": None}
            if isinstance(tasks, list) and not any(x["id"] == t["id"] for x in tasks):
                tasks.insert(0, t)
            _IDEA_TASKS.setdefault(t["id"], (_bi_dt.datetime.now(), t["goal"]))
            return {"task": t}
        return {"chat_text": idea["chat_text"]}
    return None


def _bi_re_idea(path):
    import re
    mm = re.fullmatch(r"/api/ideas/(\d+)/(accept|dismiss)", path)
    return (mm.group(1), mm.group(2)) if mm else None


# ======================================================================
# 下半部分：办事过程（GET/DELETE /api/tasks/{id}）、回顾（GET /api/insights）
# ======================================================================

import re as _re
import time as _time
from datetime import datetime as _dt, timedelta as _td
from zoneinfo import ZoneInfo as _Zone

_TZ = _Zone("Asia/Shanghai")
_STARTED = _time.monotonic()
_CANCELLED = set()


def _main():
    """serve.py 作为主程序跑时，借用它的 TASKS 和示例结果，看板和这里的状态保持一致。"""
    import __main__
    return __main__


def _now():
    return _dt.now(_TZ).replace(microsecond=0)


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _src(title, url, site):
    return {"title": title, "url": url, "site": site}


_FLIGHT_STEPS = [
    ("think", "拆成几件事：直飞的航司、12/20 去程时间、晚上回来的航班、价格", ""),
    ("search", "搜索：上海 东京 12月20日 直飞 航班", "找到 6 条结果"),
    ("read", "读网页：春秋航空 上海—东京 航线时刻", "spring.com.cn"),
    ("read", "读网页：携程 上海飞东京特价机票", "flights.ctrip.com"),
    ("search", "搜索：东京 羽田 上海 晚班 回程", "找到 5 条结果"),
    ("read", "读网页：东航 羽田—浦东 晚班 MU576", "ceair.com"),
    ("think", "对比价格和时间：去程上午、回程 20 点以后的直飞", ""),
    ("write", "整理成对比表", ""),
]
_FLIGHT_SOURCES = [
    _src("春秋航空上海—东京航线时刻表（冬季）", "https://www.ch.com/flights/sha-tyo", "ch.com"),
    _src("上海飞东京特价机票 12 月 20 日", "https://flights.ctrip.com/sha-tyo-1220", "flights.ctrip.com"),
    _src("东航 MU576 羽田—浦东 航班信息", "https://www.ceair.com/flight/mu576", "ceair.com"),
    _src("冬季东京往返机票什么时候最便宜", "https://www.zhihu.com/question/12345", "zhihu.com"),
]
_TOKYO_STEPS = [
    ("think", "拆成三块：12 月下旬的天气、穿衣建议、三天行程", ""),
    ("search", "搜索：东京 12月下旬 天气 气温", "找到 6 条结果"),
    ("read", "读网页：日本气象厅 东京 12 月平年值", "jma.go.jp"),
    ("search", "搜索：东京 冬天 穿衣 建议", "找到 6 条结果"),
    ("read", "读网页：东京观光官网 冬季旅行指南", "gotokyo.org"),
    ("search", "搜索：东京 三天 行程 浅草 上野 涩谷", "找到 5 条结果"),
    ("read", "读网页：东京三日游路线（游记）", "mafengwo.cn"),
    ("write", "整理成文档：天气、穿衣、三天行程、小提示", "存进「文档」"),
]
_TOKYO_SOURCES = [
    _src("東京 12 月の平年値（気温・降水量）", "https://www.data.jma.go.jp/obd/stats/etrn/tokyo-12", "jma.go.jp"),
    _src("GO TOKYO 冬季旅行指南：穿衣、节日与营业时间", "https://www.gotokyo.org/cn/story/winter", "gotokyo.org"),
    _src("东京三日游：浅草、上野、涩谷怎么排最顺", "https://www.mafengwo.cn/i/23456.html", "mafengwo.cn"),
    _src("年末年初东京商店休息时间汇总", "https://www.timeout.com/tokyo/new-year-closures", "timeout.com"),
]


def _steps(defs, start, gap_s):
    return [{"at": _iso(start + _td(seconds=i * gap_s)), "kind": k, "label": label, "detail": detail}
            for i, (k, label, detail) in enumerate(defs)]


def _elapsed(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m} 分 {s} 秒" if m else f"{s} 秒"


def _task(tid):
    base = next((t for t in getattr(_main(), "TASKS", []) if t.get("id") == tid), None)
    now = _now()
    if tid == 5:
        # 进行中：每过 12 秒多一步，演示「正在办」；最多做到第 7 步还没办完
        shown = min(len(_FLIGHT_STEPS) - 1, 4 + int((_time.monotonic() - _STARTED) // 12))
        start = now - _td(seconds=shown * 22 + 9)
        t = dict(base or {"id": 5, "goal": "比较一下上海到东京 12/20 的航班，直飞、晚上回来的"})
        status = "cancelled" if tid in _CANCELLED else (base or {}).get("status", "running")
        t.update({
            "status": status,
            "steps": _steps(_FLIGHT_STEPS[:shown], start, 22),
            "sources": _FLIGHT_SOURCES[:max(1, shown - 2)],
            "elapsed_text": _elapsed((now - start).total_seconds()),
            "progress": f"第 {shown} 步：{_FLIGHT_STEPS[shown - 1][1][:16]}",
            "result": "", "doc_id": None,
        })
        return t
    if tid == 4:
        start = now - _td(minutes=40)
        t = dict(base or {"id": 4, "goal": "整理东京 12 月下旬的天气、穿衣和三天行程", "status": "done", "doc_id": 104})
        t.update({
            "steps": _steps(_TOKYO_STEPS, start, 27),
            "sources": _TOKYO_SOURCES,
            "elapsed_text": "3 分 40 秒",
            "result": getattr(_main(), "TOKYO_RESULT", "") or t.get("result", ""),
        })
        return t
    return None


# ---------- 回顾 ----------

_WEEK = "一二三四五六日"
_HABIT_PATTERNS = {
    "跑步": "1101101011011101101101011101",
    "读书 20 分钟": "1111011111110111111111111111",
    "不喝含糖饮料": "0110011010001101100110100110",
}


def _habits(today):
    out = []
    for i, (name, pat) in enumerate(_HABIT_PATTERNS.items()):
        days = [{"day": (today - _td(days=27 - j)).strftime("%Y-%m-%d"), "done": pat[j] == "1"} for j in range(28)]
        out.append({"id": i + 1, "name": name, "days": days, "rate": round(sum(d["done"] for d in days) * 100 / 28)})
    return out


def _insights(range_):
    now = _now()
    today = now.date()
    if range_ == "month":
        start = today.replace(day=1)
        nxt = (start.replace(day=28) + _td(days=4)).replace(day=1)
        n = (nxt - start).days
        vals = [86, 132, 45, 0, 210, 96, 158, 72, 310, 64, 128, 0, 95, 188, 76, 142, 240, 58, 166, 92, 115, 380, 84, 136, 70,
                198, 152, 88, 124, 66, 90]
        by_day = []
        for i in range(n):
            d = start + _td(days=i)
            by_day.append({"day": d.strftime("%Y-%m-%d"), "label": str(d.day), "total": vals[i] if d <= today else 0})
        total = sum(x["total"] for x in by_day)
        prev = round(total * 1.09)
        label = f"{start.month}月1日 – {start.month}月{n}日"
        cats = [("餐饮", 0.41), ("购物", 0.22), ("交通", 0.14), ("日用", 0.11), ("娱乐", 0.08), ("医疗", 0.04)]
        goals = [{"id": 3, "title": "12 月考过 N2", "done": 2, "total": 6, "pct": 33, "moved": 2},
                 {"id": 4, "title": "年底前存够 3 万应急金", "done": 1, "total": 4, "pct": 25, "moved": 1}]
        reminders = {"done": 64, "missed": 6, "on_time_rate": 91}
        agent = {"total": 87, "by_kind": [{"label": "设提醒", "count": 26}, {"label": "记账", "count": 21},
                                          {"label": "存收藏", "count": 14}, {"label": "记下人和日子", "count": 11},
                                          {"label": "写文档", "count": 8}, {"label": "放到后台办", "count": 7}]}
        saved = {"count": 19, "top_tags": ["装修", "睡眠", "上学"]}
        people = {"contacted": 7, "upcoming": 2}
        word = "这个月"
    else:
        start = today - _td(days=today.weekday())
        vals = [120.5, 86, 230, 64.8, 312, 268.2, 154]
        by_day = []
        for i in range(7):
            d = start + _td(days=i)
            by_day.append({"day": d.strftime("%Y-%m-%d"), "label": _WEEK[i], "total": vals[i] if d <= today else 0})
        total = round(sum(x["total"] for x in by_day), 2)
        prev = round(total * 1.14)
        end = start + _td(days=6)
        label = f"{start.month}月{start.day}日 – {end.month}月{end.day}日"
        cats = [("餐饮", 0.45), ("交通", 0.18), ("购物", 0.16), ("日用", 0.12), ("娱乐", 0.09)]
        goals = [{"id": 3, "title": "12 月考过 N2", "done": 2, "total": 6, "pct": 33, "moved": 1},
                 {"id": 4, "title": "年底前存够 3 万应急金", "done": 1, "total": 4, "pct": 25, "moved": 0}]
        reminders = {"done": 18, "missed": 2, "on_time_rate": 90}
        agent = {"total": 23, "by_kind": [{"label": "设提醒", "count": 8}, {"label": "记账", "count": 5},
                                          {"label": "存收藏", "count": 4}, {"label": "记下人和日子", "count": 3},
                                          {"label": "写文档", "count": 2}, {"label": "放到后台办", "count": 1}]}
        saved = {"count": 5, "top_tags": ["睡眠", "装修"]}
        people = {"contacted": 3, "upcoming": 2}
        word = "这周"
    less = round((prev - total) * 100 / prev) if prev else 0
    highlight = f"{word}花了 {total:,.0f} 元，比上{'月' if range_ == 'month' else '周'}少 {less}%；读书连续 12 天。"
    return {
        "range": range_, "label": label, "highlight": highlight,
        "spending": {"total": total, "prev_total": prev, "by_day": by_day,
                     "by_category": [{"category": c, "total": round(total * p, 2), "pct": round(p * 100)} for c, p in cats]},
        "habits": _habits(today), "goals": goals, "reminders": reminders, "agent": agent,
        "saved": saved, "people": people,
    }


def _tasks_insights(method, path, query, body):
    m = _re.fullmatch(r"/api/tasks/(\d+)", path)
    if m:
        tid = int(m.group(1))
        if method == "GET":
            return _task(tid)
        if method == "DELETE":
            # 记下取消过，再交给 serve.py 从看板的任务列表里删掉
            _CANCELLED.add(tid)
            return None
    if path == "/api/insights" and method == "GET":
        mm = _re.search(r"(?:^|&)range=(\w+)", query or "")
        return _insights("month" if mm and mm.group(1) == "month" else "week")
    return None
