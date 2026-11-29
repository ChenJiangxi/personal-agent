"""预览用的示例数据（第十四批 A）：「它了解的你」（来源、范围、用过几次、收起来的）、录音纪要。

- GET /api/memories（?archived=1 只给收起来的）、POST /api/memories/{id}/restore、DELETE /api/memories/{id}
- GET/POST /api/recordings、POST /api/recordings/{id}/segments（multipart，不看内容）、POST /api/recordings/{id}/finish
- GET/DELETE /api/recordings/{id}；整理中的那条过 12 秒自动变成「好了」
"""

import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")


def _now():
    return datetime.now(TZ).replace(second=0, microsecond=0)


def _at(days=0, hh=9, mm=0):
    d = _now() + timedelta(days=days)
    return d.replace(hour=hh, minute=mm)


def _text(dt):
    today = _now().date()
    hm = dt.strftime("%H:%M")
    if dt.date() == today:
        return "今天 " + hm
    if dt.date() == today - timedelta(days=1):
        return "昨天 " + hm
    return f"{dt.month}月{dt.day}日 {hm}"


def _mem(i, kind, content, days, source="chat", quote="", scope=None, uses=0, used_days=None, status="active",
         reason="", until=None):
    created = _at(days, 21, 3 + i)
    return {
        "id": i, "kind": kind, "content": content, "importance": 6, "source": source, "source_text": quote,
        "source_at_text": _text(created), "scope": scope, "use_count": uses,
        "last_used_text": ("今天" if used_days == 0 else (f"{-used_days} 天前" if used_days is not None else "")),
        "status": status, "archived_reason": reason, "created_at": created.isoformat(),
        "valid_until": until.isoformat() if until else None,
    }


MOVE = {"type": "space", "id": 3, "title": "搬家"}
N2 = {"type": "goal", "id": 3, "title": "12 月考过 N2"}
MOM = {"type": "person", "id": 5, "title": "妈妈"}

MEMS = [
    _mem(1, "fact", "对芒果过敏", -40, quote="我对芒果过敏，别给我推芒果的东西", uses=12, used_days=-2),
    _mem(2, "preference", "咖啡只喝美式，不加糖", -12, quote="我只喝美式，别加糖", uses=5, used_days=-3),
    _mem(3, "fact", "工作日 9 点上班，8:55 前要打卡", -20, source="review", quote="我们 8:55 前要打卡", uses=9, used_days=0),
    _mem(4, "preference", "不吃香菜", -3, source="photo", quote="又放香菜了，我不吃香菜啊", uses=1, used_days=-1),
    _mem(5, "event", "上周五和王总在静安的「山茶」吃饭，觉得安静、适合谈事", -6, quote="山茶挺安静的，适合谈事"),
    _mem(6, "fact", "新家在浦东，12 月 20 日搬", -10, quote="新家在浦东，20 号搬", scope=MOVE, uses=4, used_days=-1),
    _mem(7, "preference", "搬家公司要能拆装家具，预算 2000 以内", -8, quote="得能拆装家具，2000 以内", scope=MOVE, uses=2,
         used_days=-4),
    _mem(8, "plan", "每天背 50 个 N2 单词，周末做一套真题", -15, source="page", scope=N2, uses=6, used_days=0),
    _mem(9, "fact", "膝盖不好，爬楼梯会疼", -30, source="chat", quote="她膝盖不好，爬楼梯疼", scope=MOM, uses=3, used_days=-6),
    _mem(10, "fact", "喜欢喝普洱，熟普", -25, source="journal", scope=MOM),
]
ARCHIVED = [
    _mem(21, "plan", "11 月 2 日去杭州出差两天", -40, quote="2 号去杭州出差", status="archived", reason="过期了",
         until=_at(-27)),
    _mem(22, "event", "楼下那家面馆周一休息", -220, status="archived", reason="很久没用到"),
    _mem(23, "plan", "国庆带女儿去迪士尼", -70, quote="国庆想带她去迪士尼", status="archived", reason="过期了", until=_at(-55)),
]

PROFILE = {
    "directives": "提醒要提前说具体时间，不说「待会儿」；\n别在晚上 11 点后打扰，早上 8 点前也别发；\n回复简短，能一句说完就一句。",
    "core": "在上海工作，工作日 9 点上班，8:55 前要打卡；\n女儿上小学二年级，周三 16:30 放学；\n对芒果过敏；每月 28 号给房东交房租 3200 元。",
    "updated_at": _at(0, 3, 0).isoformat(),
}


def _groups():
    out = [{"key": "general", "title": "关于你"}]
    for sc in (MOVE, N2, MOM):
        if any(m["scope"] == sc for m in MEMS):
            out.append({"key": f"{sc['type']}:{sc['id']}", "title": sc["title"]})
    return out


def _memories(method, path, query):
    if path == "/api/memories" and method == "GET":
        archived = "archived=1" in (query or "")  # serve.py 传来的是原始查询串
        return {"profile": PROFILE, "items": ARCHIVED if archived else MEMS, "groups": _groups(),
                "archived_count": len(ARCHIVED)}
    m = re.fullmatch(r"/api/memories/(\d+)/restore", path)
    if m and method == "POST":
        mid = int(m.group(1))
        hit = next((x for x in ARCHIVED if x["id"] == mid), None)
        if hit is None:
            return {"detail": "找不到这条记忆"}
        ARCHIVED.remove(hit)
        hit = dict(hit, status="active", archived_reason="", valid_until=None)
        MEMS.insert(0, hit)
        return hit
    m = re.fullmatch(r"/api/memories/(\d+)", path)
    if m and method == "DELETE":
        mid = int(m.group(1))
        MEMS[:] = [x for x in MEMS if x["id"] != mid]
        return {"ok": True}
    return None


# ---------------------------------------------------------------------
# 录音纪要

def _rec(i, title, days, secs, status, summary=None, doc_id=None, error="", done_at=None):
    return {"id": i, "title": title, "status": status, "seconds": secs,
            "duration_text": f"{secs // 60} 分 {secs % 60} 秒" if secs >= 60 else f"{secs} 秒",
            "segments": max(1, secs // 600 + 1), "created_at": _at(days, 10, 0).isoformat(), "summary": summary,
            "doc_id": doc_id, "error": error, "_done_at": done_at}


WEEKLY = {
    "points": ["新版本推迟到 12 月 15 日上线，测试再加一周", "客户反馈主要集中在导出慢和登录老掉线", "下季度招一名前端"],
    "decisions": ["导出改成后台生成，好了再通知", "登录态延长到 30 天"],
    "todos": [{"title": "周五前把报价单发给王总", "due": "2026-12-05", "owner": "我"},
              {"title": "整理客户反馈清单", "due": "", "owner": "我"},
              {"title": "出前端招聘 JD", "due": "2026-12-03", "owner": "小林"}],
}
RECS = [
    _rec(4, "周会：新版本延期和客户反馈", -1, 1834, "done", WEEKLY, doc_id=101),
    _rec(3, "和房东聊续租", -6, 412, "done", {"points": ["房租不涨，续一年", "空调坏了房东下周派人修"], "decisions": ["续租一年，押一付三"],
                                                 "todos": [{"title": "周日前签续租合同", "due": "", "owner": "我"}]}, doc_id=101),
    _rec(2, "录音", -9, 45, "failed", error="没识别出说话的内容"),
]
_next_id = [10]


def _out(r):
    r = dict(r)
    if r["status"] == "processing" and r.get("_done_at") and time.time() >= r["_done_at"]:
        for x in RECS:
            if x["id"] == r["id"]:
                x.update(status="done", title="产品评审：首页改版", summary={
                    "points": ["首页改成按功能分组", "颜色只留在图标上"], "decisions": ["这周五前出第二稿"],
                    "todos": [{"title": "周五前出首页第二稿", "due": "2026-12-05", "owner": "我"}]}, doc_id=101)
                r = dict(x)
    r.pop("_done_at", None)
    return r


def _recordings(method, path):
    if path == "/api/recordings" and method == "GET":
        return {"items": [_out(r) for r in RECS if r["status"] != "recording"]}
    if path == "/api/recordings" and method == "POST":
        _next_id[0] += 1
        r = _rec(_next_id[0], "", 0, 0, "recording")
        RECS.insert(0, r)
        return _out(r)
    m = re.fullmatch(r"/api/recordings/(\d+)(/segments|/finish)?", path)
    if not m:
        return None
    rid = int(m.group(1))
    r = next((x for x in RECS if x["id"] == rid), None)
    if r is None:
        return {"detail": "找不到这段录音"}
    if m.group(2) == "/segments" and method == "POST":
        r["segments"] = (r["segments"] or 0) + 1
        r["seconds"] = (r["seconds"] or 0) + 30
        return {"segments": r["segments"], "seconds": r["seconds"]}
    if m.group(2) == "/finish" and method == "POST":
        r.update(status="processing", title=r["title"] or "录音", _done_at=time.time() + 12)
        secs = r["seconds"] or 30
        r["duration_text"] = f"{secs // 60} 分 {secs % 60} 秒" if secs >= 60 else f"{secs} 秒"
        return _out(r)
    if method == "GET":
        out = _out(r)
        out["transcript"] = "（预览里没有原文）"
        return out
    if method == "DELETE":
        RECS[:] = [x for x in RECS if x["id"] != rid]
        return {"ok": True}
    return None


def handle(method, path, query, body):
    out = _memories(method, path, query if isinstance(query, str) else "")
    if out is not None:
        return out
    return _recordings(method, path)
