"""预览用的示例数据（第十二批 B）：关注的话题、导出和注销、人的电话和地址、早报里的「你关注的」和昨天步数。

handle(method, path, query, body) -> dict | None；mock_extra.handle 先问这里。
"""

import re
from datetime import timedelta


def _main():
    import __main__
    return __main__


def _now():
    return _main().NOW


def _iso(dt):
    return dt.isoformat()


# ---------- 关注的话题 ----------

TOPICS = [
    {"id": 1, "title": "AI 圈新闻", "query": "人工智能 大模型 最新进展", "enabled": True,
     "latest": {"day_text": "今天 07:20", "items": [
         {"title": "国产大模型开始按「办成一件事」收费", "summary": "几家厂商把 agent 按完成的任务计价，不再按 token。",
          "url": "https://36kr.com/p/ai-agent-pricing", "site": "36kr.com"},
         {"title": "手机端小模型能离线做会议纪要了", "summary": "新发布的 3B 模型在手机上跑，一小时录音两分钟出纪要。",
          "url": "https://www.ifanr.com/ai-notes", "site": "ifanr.com"},
         {"title": "研究：每天和 AI 助理聊 10 分钟的人更少忘事", "summary": "一项 800 人的随访研究，提醒类功能最常用。",
          "url": "https://www.thepaper.cn/ai-memory", "site": "thepaper.cn"}]}},
    {"id": 2, "title": "东京机票", "query": "上海 东京 12 月 机票 价格", "enabled": True,
     "latest": {"day_text": "今天 07:21", "items": [
         {"title": "春秋 12 月中旬往返 1,680 起", "summary": "比上周便宜 220，周二周三出发最便宜。",
          "url": "https://flights.ctrip.com/sha-tyo", "site": "ctrip.com"}]}},
    {"id": 3, "title": "我买的基金", "query": "沪深300 指数 今日 涨跌", "enabled": False, "latest": None},
]
_REFRESHED = {}
EXAMPLES = [
    {"title": "AI 圈新闻", "query": "人工智能 大模型 最新进展"},
    {"title": "装修灵感", "query": "小户型 装修 收纳 案例"},
    {"title": "孩子学校通知", "query": "徐汇区 小学 放假 通知"},
    {"title": "演唱会开票", "query": "上海 演唱会 开票 本月"},
]


def _topic_out(t):
    return dict(t, created_at=_iso(_now() - timedelta(days=t["id"] * 3)))


def _topics(method, path, body):
    if path == "/api/topics" and method == "GET":
        return {"items": [_topic_out(t) for t in TOPICS], "examples": EXAMPLES}
    if path == "/api/topics" and method == "POST":
        title = (body.get("title") or "").strip()[:20] or "新话题"
        t = {"id": max([x["id"] for x in TOPICS] + [0]) + 1, "title": title,
             "query": (body.get("query") or "").strip() or title, "enabled": True, "latest": None}
        TOPICS.append(t)
        return _topic_out(t)
    m = re.fullmatch(r"/api/topics/(\d+)(/refresh)?", path)
    if not m:
        return None
    t = next((x for x in TOPICS if x["id"] == int(m.group(1))), None)
    if t is None:
        return {"detail": "找不到这个话题"}
    if m.group(2) and method == "POST":
        now = _now()
        t["latest"] = {"day_text": f"今天 {now:%H:%M}", "items": [
            {"title": f"{t['title']}：刚查到的一条", "summary": "预览里的示例内容，真机上是这一小时内查到的新消息。",
             "url": "https://example.com/" + str(t["id"]), "site": "example.com"}]}
        _REFRESHED[t["id"]] = now
        return _topic_out(t)
    if method == "PATCH":
        for k in ("title", "query", "enabled"):
            if k in body and body[k] is not None:
                t[k] = body[k]
        return _topic_out(t)
    if method == "DELETE":
        TOPICS[:] = [x for x in TOPICS if x["id"] != t["id"]]
        return {"ok": True}
    return None


# ---------- 人的电话和地址：给 serve.py 的 person_out 补上这两个字段 ----------

CONTACT = {5: {"phone": "13800001234", "address": "上海市徐汇区宛平南路 88 弄 3 号"}}


def _install_person():
    m = _main()
    if getattr(m, "_b12b_person", False) or not hasattr(m, "person_out"):
        return
    orig = m.person_out

    def person_out(p, *a, **kw):
        out = orig(p, *a, **kw)
        extra = CONTACT.get(p.get("id") if isinstance(p, dict) else None, {})
        out.setdefault("phone", extra.get("phone", ""))
        out.setdefault("address", extra.get("address", ""))
        return out

    m.person_out = person_out
    m._b12b_person = True


def _people(method, path, body):
    m = re.fullmatch(r"/api/people/(\d+)", path)
    if not m or method != "PATCH":
        return None
    pid = int(m.group(1))
    if not any(k in body for k in ("phone", "address")):
        return None
    c = CONTACT.setdefault(pid, {"phone": "", "address": ""})
    for k in ("phone", "address"):
        if k in body:
            c[k] = str(body[k] or "")
    rest = {k for k in body if k not in ("phone", "address")}
    if rest:
        return None  # 还有别的字段：交给 serve.py 改，返回时 person_out 会带上电话地址
    p = _main()._person(pid)
    return _main().person_out(p) if p else {"detail": "找不到这个人"}


# ---------- 早报：加「你关注的」一页、封面上的昨天步数 ----------

def _briefing(method, path):
    if path != "/api/briefing/today" or method != "GET":
        return None
    import mock_extra

    b = mock_extra._briefing()
    slides = b.get("slides") or []
    if slides and slides[0].get("type") == "cover":
        slides[0]["steps_yesterday"] = 9123
    items = []
    for t in TOPICS:
        if t["enabled"] and t["latest"]:
            for it in t["latest"]["items"][:2]:
                items.append(dict(it, topic=t["title"]))
    if items:
        slides.append({"type": "topics", "title": "你关注的", "items": items[:4]})
    return {"briefing": b}


# ---------- 导出和注销 ----------

def _account(method, path):
    if path == "/api/me/export" and method == "GET":
        return {"ok": True, "note": "预览里不真打包"}
    if path == "/api/me/delete" and method == "POST":
        return {"ok": True}
    return None


def handle(method, path, query, body):
    _install_person()
    body = body if isinstance(body, dict) else {}
    for fn in (lambda: _topics(method, path, body), lambda: _people(method, path, body),
               lambda: _briefing(method, path), lambda: _account(method, path)):
        out = fn()
        if out is not None:
            return out
    return None
