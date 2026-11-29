"""预览用的示例数据（第十二批 A：微信运动、日记、回顾里的步数和心情）。

mock_extra.handle 先问这里；返回 None 就交给后面的处理。
- POST /api/werun、GET /api/steps
- GET /api/journal、PUT/DELETE /api/journal/{day}
- GET /api/insights：在原来的示例回顾上加 steps、moods
- PATCH /api/me：记下 werun、step_goal、reflection、reflection_time，再交给 serve.py
导入时给示例用户加上 werun=true 等字段（serve.py 的 USER），「今天」页就会显示步数块。
"""

import random
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
WEEK = "一二三四五六日"


def _today():
    return datetime.now(TZ).date()


def _user():
    import __main__

    return getattr(__main__, "USER", None)


_u = _user()
if isinstance(_u, dict):
    _u.setdefault("werun", True)
    _u.setdefault("step_goal", 8000)
    _u.setdefault("reflection", True)
    _u.setdefault("reflection_time", "21:30")


# ======================================================================
# 步数
# ======================================================================

_rng = random.Random(12)
_STEPS = {}
for _i in range(60):
    _d = _today() - timedelta(days=_i)
    _STEPS[_d] = _rng.choice([4200, 5600, 6900, 8300, 9100, 10400, 12034, 7600, 3100, 8800])
_STEPS[_today()] = 6423
_SYNCED = {"at": None}


def _goal():
    u = _user() or {}
    return int(u.get("step_goal", 8000) or 0)


def _steps_out():
    t = _today()
    goal = _goal()
    days = []
    for i in range(6, -1, -1):
        d = t - timedelta(days=i)
        v = _STEPS.get(d, 0)
        days.append({"day": d.isoformat(), "label": WEEK[d.weekday()], "steps": v, "hit": bool(goal and v >= goal)})
    streak = 0
    d = t if goal and _STEPS.get(t, 0) >= goal else t - timedelta(days=1)
    while goal and _STEPS.get(d, 0) >= goal:
        streak += 1
        d -= timedelta(days=1)
    week = [x["steps"] for x in days]
    best = max(days, key=lambda x: x["steps"])
    synced = ""
    if _SYNCED["at"]:
        mins = int((datetime.now(TZ) - _SYNCED["at"]).total_seconds() // 60)
        synced = "刚刚" if mins < 1 else f"{mins} 分钟前"
    return {"today": _STEPS.get(t, 0), "goal": goal, "pct": min(100, round(_STEPS.get(t, 0) * 100 / goal)) if goal else 0,
            "synced_at_text": synced, "days": days, "avg_7d": round(sum(week) / len(week)),
            "best": {"day": best["day"], "steps": best["steps"]}, "streak": streak}


# ======================================================================
# 日记
# ======================================================================

def _day_text(d):
    return f"{d.month}月{d.day}日 周{'一二三四五六日'[d.weekday()]}"


_SAMPLES = [
    (4, "下午和妈妈视频，她说膝盖好多了。晚上跑了 5 公里，配速比上周快了一点。", ["和妈妈视频", "跑了 5 公里"]),
    (3, "加班到八点，周报总算交了。", ["周报交了"]),
    (5, "N2 模拟题第一次过了及格线！奖励自己一杯奶茶。", ["N2 模拟题及格", "奶茶"]),
    (2, "睡得不好，下午开会走神。", []),
    (4, "和小林去看了装修的材料市场，定了瓷砖。", ["定了瓷砖"]),
    (3, "", []),
    (4, "周末在家整理了书架，翻出好多旧照片。", ["整理书架", "旧照片"]),
    (1, "感冒了，请了半天假。", ["感冒请假"]),
    (5, "女儿家长会被老师表扬了。", ["女儿被表扬"]),
]
_JOURNAL = {}
_t0 = _today()
for _i, _k in enumerate([1, 2, 3, 5, 6, 8, 9, 10, 12, 13, 15, 16, 19, 20, 22, 24, 26, 27, 29, 31, 33, 36, 40, 44]):
    _d = _t0 - timedelta(days=_k)
    _m, _txt, _hl = _SAMPLES[_i % len(_SAMPLES)]
    _JOURNAL[_d] = {"mood": _m, "text": _txt, "highlights": _hl, "source": "chat" if _i % 3 == 0 else "page"}
_JOURNAL[_t0] = {"mood": 4, "text": "下午和妈妈视频，她说膝盖好多了，周末想去公园走走。晚上跑了 5 公里。",
                 "highlights": ["和妈妈视频", "妈妈膝盖好多了", "跑了 5 公里"], "source": "chat"}


def _entry_out(d, e):
    return {"id": int(d.strftime("%Y%m%d")), "day": d.isoformat(), "day_text": _day_text(d), "mood": e.get("mood"),
            "text": e.get("text", ""), "highlights": e.get("highlights", []), "source": e.get("source", "page"),
            "updated_at": datetime.now(TZ).isoformat(timespec="seconds")}


def _journal_list(query):
    before = None
    m = re.search(r"(?:^|&)before=(\d{4}-\d{2}-\d{2})", query or "")
    if m:
        before = date.fromisoformat(m.group(1))
    lm = re.search(r"(?:^|&)limit=(\d+)", query or "")
    limit = min(60, int(lm.group(1))) if lm else 30
    t = _today()
    days = sorted((d for d in _JOURNAL if d != t and (before is None or d < before)), reverse=True)
    page = days[:limit]
    return {"items": [_entry_out(d, _JOURNAL[d]) for d in page], "has_more": len(days) > limit,
            "today": _entry_out(t, _JOURNAL[t]) if t in _JOURNAL and before is None else None}


# ======================================================================
# 回顾：步数、心情
# ======================================================================

def _insights_extra(out, range_):
    t = _today()
    n = 7 if range_ == "week" else 30
    start = t - timedelta(days=t.weekday()) if range_ == "week" else t - timedelta(days=n - 1)
    goal = _goal()
    days, moods = [], []
    for i in range(n):
        d = start + timedelta(days=i)
        label = WEEK[d.weekday()] if range_ == "week" else str(d.day)
        future = d > t
        v = 0 if future else _STEPS.get(d, 0)
        days.append({"day": d.isoformat(), "label": label, "steps": v, "hit": bool(goal and v >= goal)})
        e = None if future else _JOURNAL.get(d)
        moods.append({"day": d.isoformat(), "label": label, "mood": e.get("mood") if e else None})
    real = [x["steps"] for x in days if x["steps"]]
    marked = [x["mood"] for x in moods if x["mood"]]
    out = dict(out)
    out["steps"] = {"avg": round(sum(real) / len(real)) if real else 0, "goal": goal,
                    "hit_days": sum(1 for x in days if x["hit"]), "days": days}
    out["moods"] = {"avg": round(sum(marked) / len(marked), 1) if marked else None, "days": moods,
                    "top": ["和妈妈视频", "跑步", "N2 备考"]}
    return out


# ======================================================================

def handle(method, path, query, body):
    if path == "/api/werun" and method == "POST":
        u = _user()
        if isinstance(u, dict):
            u["werun"] = True
        _SYNCED["at"] = datetime.now(TZ)
        return _steps_out()
    if path == "/api/steps" and method == "GET":
        return _steps_out()
    if path == "/api/me" and method == "PATCH":
        u = _user()
        if isinstance(u, dict) and isinstance(body, dict):
            for k in ("werun", "step_goal", "reflection", "reflection_time"):
                if k in body:
                    u[k] = body[k]
        return None  # 其余字段交给 serve.py，返回的用户里带上面这几个
    if path == "/api/journal" and method == "GET":
        return _journal_list(query)
    m = re.fullmatch(r"/api/journal/(\d{4}-\d{2}-\d{2})", path)
    if m:
        d = date.fromisoformat(m.group(1))
        if method == "PUT":
            e = _JOURNAL.setdefault(d, {"mood": None, "text": "", "highlights": [], "source": "page"})
            if "mood" in body:
                e["mood"] = body.get("mood")
            if "text" in body:
                e["text"] = str(body.get("text") or "")
            e["source"] = "page"
            return _entry_out(d, e)
        if method == "DELETE":
            _JOURNAL.pop(d, None)
            return {"ok": True}
    if path == "/api/insights" and method == "GET":
        import mock_extra

        mm = re.search(r"(?:^|&)range=(\w+)", query or "")
        range_ = "month" if mm and mm.group(1) == "month" else "week"
        base = mock_extra._tasks_insights(method, path, query, body)
        if base is not None:
            return _insights_extra(base, range_)
    return None
