"""预览用的示例数据（第十四批 B）：健康、体检报告、导入账单、自动化里的「网页有变化」。

- GET /api/health、GET/POST /api/health/metrics、DELETE /api/health/metrics/{id}
- DELETE /api/health/meals/{id}、PATCH /api/health/medications/{id}
- POST /api/health/reports（上传后读体检单）、GET/DELETE /api/health/reports/{id}
- POST /api/bills/import（multipart，示例里不看文件内容）、POST /api/bills/import/confirm
- 自动化列表里多一条 web_change（直接加进 mock_arch.AUTOMATIONS）
"""

import copy
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
WEEK = "一二三四五六日"


def _now():
    return datetime.now(TZ).replace(second=0, microsecond=0)


def _iso(dt):
    return dt.isoformat()


def _when_text(dt):
    today = _now().date()
    d = dt.date()
    hm = dt.strftime("%H:%M")
    if d == today:
        return "今天 " + hm
    if d == today - timedelta(days=1):
        return "昨天 " + hm
    return f"{d.month}月{d.day}日 {hm}"


# ---------------------------------------------------------------------
# 健康
# ---------------------------------------------------------------------

_UNITS = {"weight": "kg", "bp": "mmHg", "glucose": "mmol/L", "heart_rate": "次/分", "sleep": "小时", "temperature": "°C"}
_METRICS = []  # [{id, kind, value, value2, measured_at, note}]
_SEQ = {"metric": 100, "report": 10}


def _seed_metrics():
    now = _now()
    base = now.replace(hour=7, minute=30)
    weights = [63.4, 63.2, 63.3, 63.0, 62.9, 63.1, 62.8, 62.7, 62.9, 62.6, 62.5, 62.6, 62.4, 62.3]
    for i, w in enumerate(weights):
        _METRICS.append({"kind": "weight", "value": w, "value2": None,
                         "measured_at": base - timedelta(days=(len(weights) - 1 - i) * 2), "note": ""})
    bps = [(132, 86), (128, 84), (135, 88), (126, 82), (129, 83), (124, 80), (128, 82)]
    for i, (a, b) in enumerate(bps):
        _METRICS.append({"kind": "bp", "value": a, "value2": b,
                         "measured_at": (now - timedelta(days=(len(bps) - 1 - i) * 3)).replace(hour=21, minute=10),
                         "note": "睡前" if i % 2 else ""})
    for i, g in enumerate([5.9, 6.1, 5.7, 5.8]):
        _METRICS.append({"kind": "glucose", "value": g, "value2": None,
                         "measured_at": (now - timedelta(days=(3 - i) * 5)).replace(hour=7, minute=5), "note": "空腹"})
    for i, h in enumerate([7.5, 6.2, 7.0, 8.1, 6.8, 7.2, 6.5, 7.4, 7.9, 6.9]):
        _METRICS.append({"kind": "sleep", "value": h, "value2": None,
                         "measured_at": (now - timedelta(days=9 - i)).replace(hour=7, minute=0), "note": ""})
    for i, m in enumerate(_METRICS):
        m["id"] = i + 1


_seed_metrics()


def _metric_out(m):
    unit = _UNITS.get(m["kind"], "")
    v = m["value"]
    vs = ("%g" % v)
    text = f"{vs}/{'%g' % m['value2']} {unit}" if m["kind"] == "bp" else f"{vs} {unit}"
    return {"id": m["id"], "kind": m["kind"], "value": v, "value2": m.get("value2"), "unit": unit, "text": text,
            "measured_at": _iso(m["measured_at"]), "measured_text": _when_text(m["measured_at"]), "note": m.get("note") or ""}


def _metric_block(kind):
    rows = sorted((m for m in _METRICS if m["kind"] == kind), key=lambda m: m["measured_at"])
    cutoff = _now() - timedelta(days=30)
    recent = [m for m in rows if m["measured_at"] >= cutoff]
    by_day = {}
    for m in recent:
        by_day[m["measured_at"].date().isoformat()] = m["value"]
    return {"latest": _metric_out(rows[-1]) if rows else None,
            "days": [{"day": d, "value": v} for d, v in sorted(by_day.items())]}


_REPORTS = {
    5: {"id": 5, "title": "2026 年度体检", "date": "2026-11-20",
        "attachment": {"id": 601, "kind": "image", "name": "体检报告第2页.jpg", "size": 482113,
                       "url": "/mock/shot.svg"},
        "items": [
            {"name": "总胆固醇", "value": "5.8", "unit": "mmol/L", "ref": "3.1–5.7", "flag": "high"},
            {"name": "甘油三酯", "value": "1.92", "unit": "mmol/L", "ref": "0.45–1.70", "flag": "high"},
            {"name": "低密度脂蛋白", "value": "3.31", "unit": "mmol/L", "ref": "≤3.37", "flag": "normal"},
            {"name": "高密度脂蛋白", "value": "1.25", "unit": "mmol/L", "ref": "≥1.04", "flag": "normal"},
            {"name": "空腹血糖", "value": "5.6", "unit": "mmol/L", "ref": "3.9–6.1", "flag": "normal"},
            {"name": "尿酸", "value": "402", "unit": "μmol/L", "ref": "208–428", "flag": "normal"},
            {"name": "谷丙转氨酶", "value": "28", "unit": "U/L", "ref": "9–50", "flag": "normal"},
            {"name": "血红蛋白", "value": "146", "unit": "g/L", "ref": "130–175", "flag": "normal"},
            {"name": "维生素 D", "value": "18.6", "unit": "ng/mL", "ref": "30–100", "flag": "low"},
        ],
        "summary": "三项不在参考范围：总胆固醇、甘油三酯略高，维生素 D 偏低。血脂这两项和饮食、运动关系大，"
                   "一般建议少吃油炸和甜食、每周运动 150 分钟，3–6 个月后复查；维生素 D 偏低很常见，可以多晒太阳，"
                   "要不要补充问一下医生。其余指标都在正常范围。",
        "created_at": _iso(_now() - timedelta(days=9))},
    4: {"id": 4, "title": "血常规复查", "date": "2026-08-03", "attachment": None,
        "items": [
            {"name": "白细胞", "value": "6.2", "unit": "10^9/L", "ref": "3.5–9.5", "flag": "normal"},
            {"name": "血小板", "value": "231", "unit": "10^9/L", "ref": "125–350", "flag": "normal"},
        ],
        "summary": "两项都在参考范围内。", "created_at": _iso(_now() - timedelta(days=118))},
}


def _report_out(r, with_items=True):
    out = copy.deepcopy(r)
    out["abnormal_count"] = sum(1 for x in r["items"] if x.get("flag") in ("high", "low"))
    if not with_items:
        out.pop("items", None)
    return out


_MEALS = [
    {"id": 31, "meal": "breakfast", "items": [{"name": "牛奶燕麦", "amount": "一碗", "kcal": 280},
                                              {"name": "水煮蛋", "amount": "1 个", "kcal": 75}], "hour": 7, "minute": 40},
    {"id": 32, "meal": "lunch", "items": [{"name": "牛肉面", "amount": "一碗", "kcal": 550},
                                          {"name": "拍黄瓜", "amount": "一份", "kcal": 80}], "hour": 12, "minute": 10},
    {"id": 33, "meal": "snack", "items": [{"name": "拿铁", "amount": "中杯", "kcal": 190}], "hour": 15, "minute": 20},
]

_MEDS = [
    {"id": 2, "name": "降压药（缬沙坦）", "dose": "1 片", "times": ["08:00"], "active": True, "reminder_ids": [31]},
    {"id": 3, "name": "维生素 D3", "dose": "1 粒", "times": ["12:30"], "active": True, "reminder_ids": [32]},
]


def _meal_out(m):
    at = _now().replace(hour=m["hour"], minute=m["minute"])
    return {"id": m["id"], "meal": m["meal"], "items": m["items"], "kcal": sum(x["kcal"] for x in m["items"]),
            "attachment": None, "eaten_text": _when_text(at)}


def _steps():
    try:
        import mock_b12a
        return mock_b12a._steps_out()
    except Exception:  # noqa: BLE001
        return None


def _health():
    meals = [_meal_out(m) for m in _MEALS]
    return {
        "metrics": {k: _metric_block(k) for k in ("weight", "bp", "glucose", "heart_rate", "sleep")},
        "steps": _steps(),
        "reports": [_report_out(r, False) for r in sorted(_REPORTS.values(), key=lambda r: r["date"], reverse=True)][:5],
        "meals_today": {"kcal": sum(m["kcal"] for m in meals), "items": meals},
        "medications": copy.deepcopy(_MEDS),
    }


def _health_routes(method, path, query, body):
    if path == "/api/health" and method == "GET":
        return _health()
    if path == "/api/health/metrics" and method == "GET":
        q = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        kind = q.get("kind", "weight")
        rows = sorted((m for m in _METRICS if m["kind"] == kind), key=lambda m: m["measured_at"], reverse=True)
        return {"items": [_metric_out(m) for m in rows]}
    if path == "/api/health/metrics" and method == "POST":
        b = body or {}
        _SEQ["metric"] += 1
        m = {"id": _SEQ["metric"], "kind": b.get("kind") or "weight", "value": float(b.get("value") or 0),
             "value2": float(b["value2"]) if b.get("value2") else None, "measured_at": _now(), "note": b.get("note") or ""}
        _METRICS.append(m)
        return _metric_out(m)
    m = re.fullmatch(r"/api/health/metrics/(\d+)", path)
    if m and method == "DELETE":
        mid = int(m.group(1))
        _METRICS[:] = [x for x in _METRICS if x["id"] != mid]
        return {"ok": True}
    m = re.fullmatch(r"/api/health/meals/(\d+)", path)
    if m and method == "DELETE":
        mid = int(m.group(1))
        _MEALS[:] = [x for x in _MEALS if x["id"] != mid]
        return {"ok": True}
    m = re.fullmatch(r"/api/health/medications/(\d+)", path)
    if m and method == "PATCH":
        med = next((x for x in _MEDS if x["id"] == int(m.group(1))), None)
        if med is None:
            return None
        if isinstance((body or {}).get("active"), bool):
            med["active"] = body["active"]
        return copy.deepcopy(med)
    if path == "/api/health/reports" and method == "POST":
        time.sleep(2.5)  # 真的要读几十秒；预览里等一下，看得到「正在读体检单」
        _SEQ["report"] += 1
        rid = _SEQ["report"]
        r = copy.deepcopy(_REPORTS[5])
        r.update(id=rid, title="体检单（刚上传）", date=_now().date().isoformat(), created_at=_iso(_now()))
        _REPORTS[rid] = r
        return _report_out(r)
    m = re.fullmatch(r"/api/health/reports/(\d+)", path)
    if m:
        r = _REPORTS.get(int(m.group(1)))
        if r is None:
            return None
        if method == "GET":
            return _report_out(r)
        if method == "DELETE":
            _REPORTS.pop(r["id"], None)
            return {"ok": True}
    return None


# ---------------------------------------------------------------------
# 导入账单
# ---------------------------------------------------------------------

def _bill_import(method, path):
    if path == "/api/bills/import" and method == "POST":
        time.sleep(1.2)
        return {
            "token": "imp_preview", "source": "wechat", "period": "2026-08-01 – 2026-10-31",
            "transactions": 312, "spent": 18234.5,
            "candidates": [
                {"key": "k1", "name": "腾讯视频 VIP", "amount": 25.0, "cycle": "monthly", "cycle_text": "每月",
                 "count": 3, "last_date": "2026-10-12", "next_due": "2026-12-12", "already": False,
                 "why": "每月 12 号左右扣 25 元，连续 3 个月"},
                {"key": "k2", "name": "网易云音乐 黑胶 VIP", "amount": 15.0, "cycle": "monthly", "cycle_text": "每月",
                 "count": 3, "last_date": "2026-10-28", "next_due": "2026-12-28", "already": False,
                 "why": "每月 28 号扣 15 元，商品名写着「连续包月」"},
                {"key": "k3", "name": "百度网盘 超级会员", "amount": 298.0, "cycle": "yearly", "cycle_text": "每年",
                 "count": 1, "last_date": "2026-09-03", "next_due": "2027-09-03", "already": False,
                 "why": "9 月 3 日扣 298 元，写着「自动续费」"},
                {"key": "k4", "name": "宽带", "amount": 199.0, "cycle": "monthly", "cycle_text": "每月",
                 "count": 3, "last_date": "2026-10-15", "next_due": "2026-12-15", "already": True,
                 "why": "每月 15 号扣 199 元"},
            ],
            "top_merchants": [
                {"name": "美团", "total": 2310.5, "count": 41}, {"name": "盒马", "total": 1876.2, "count": 18},
                {"name": "滴滴出行", "total": 964.0, "count": 23}, {"name": "京东", "total": 812.9, "count": 6},
            ],
        }
    if path == "/api/bills/import/confirm" and method == "POST":
        return {"bills": [{"id": 90 + i} for i in range(2)]}
    return None


# ---------------------------------------------------------------------
# 自动化：多一条「网页有变化」
# ---------------------------------------------------------------------

def _add_web_change():
    import mock_arch

    if any(a["id"] == 7 for a in mock_arch.AUTOMATIONS):
        return
    now = _now()
    mock_arch.AUTOMATIONS.insert(1, {
        "id": 7, "title": "书架降到 900 以下告诉我",
        "trigger": {"type": "web_change", "url": "https://www.mujijiaju.com/p/shelf-4x4", "watch": "方格书架 4×4 的价格",
                    "condition": "低于 900", "every_hours": 6},
        "trigger_text": "网页上「方格书架 4×4 的价格」变了（低于 900 时）",
        "action": "告诉我现在多少钱、和上次比降了多少，附上链接",
        "tools": [], "tools_text": [],
        "enabled": True, "feature": "web", "next_text": "",
        "state": {"value": "999 元", "checked_text": _when_text(now.replace(hour=9, minute=0))},
        "created_at": _iso(now - timedelta(days=4)),
    })
    mock_arch.RUNS.setdefault(7, [
        {"id": 71, "at": _iso(now - timedelta(days=2)), "at_text": "2 天前 15:00", "status": "skipped",
         "trigger_text": "价格从 1,099 元变成 999 元", "summary": "降了，但还没到 900，先不打扰你", "actions": []},
    ])


def handle(method, path, query, body):
    _add_web_change()
    out = _health_routes(method, path, query, body)
    if out is not None:
        return out
    return _bill_import(method, path)
