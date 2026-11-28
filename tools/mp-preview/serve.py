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


def next_weekday(hh, mm, weekdays):
    for i in range(0, 15):
        c = (NOW + timedelta(days=i)).replace(hour=hh, minute=mm)
        if c.isoweekday() in weekdays and c > NOW:
            return c.isoformat(timespec="seconds")
    return NOW.isoformat()


USER = {"id": 1, "has_oa": True, "timezone": "Asia/Shanghai", "nag_interval_min": 10, "nag_max": 2, "credits": 2}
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

# (id, role, text, channel, 天偏移, 时, 分, occurrence_id)
MESSAGES = [
    (1, "user", "工作日早上 8:55 提醒我上班打卡", "oa", -1, 22, 10, None),
    (2, "assistant", "设好了：工作日（周一到周五）08:55 提醒你打卡，没确认我会追问。", "oa", -1, 22, 10, None),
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
]


def msg_out(m):
    mid, role, text, ch, d, hh, mm, occ = m
    return {"id": mid, "role": role, "text": text, "channel": ch, "created_at": at(d, hh, mm),
            "occurrence": OCCURRENCES.get(occ) if occ else None}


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
]

MEMORIES = [
    {"id": 4, "content": "女儿每周三 16:30 放学", "created_at": at(0, 19, 2)},
    {"id": 3, "content": "每月 28 号给房东交房租 3200 元", "created_at": at(-3, 10, 0)},
    {"id": 2, "content": "工作日 9 点上班，8:55 前要打卡", "created_at": at(-1, 22, 10)},
    {"id": 1, "content": "对芒果过敏", "created_at": at(-5, 12, 30)},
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
            return self._json({"items": [msg_out(m) for m in MESSAGES], "has_more": False})
        if path == "/api/board":
            pending = [o for o in OCCURRENCES.values() if o["status"] in ("sent", "pending")]
            recent = sorted((o for o in OCCURRENCES.values() if o["status"] not in ("sent", "pending")),
                            key=lambda o: o["scheduled_at"], reverse=True)
            upcoming = sorted((r for r in REMINDERS if r["status"] == "active"), key=lambda r: r["next_fire_at"])
            return self._json({"pending": pending, "upcoming": upcoming, "recent": recent})
        m = re.fullmatch(r"/api/occurrences/(\d+)", path)
        if m and int(m.group(1)) in OCCURRENCES:
            return self._json(OCCURRENCES[int(m.group(1))])
        if path == "/api/memories":
            return self._json({"items": MEMORIES})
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
            return self._chat(body.get("text", ""))
        return self._json({"detail": "not found"}, 404)

    def do_PATCH(self):
        body = self._body()
        for k in ("timezone", "nag_interval_min", "nag_max"):
            if k in body:
                USER[k] = body[k]
        return self._json({"user": USER, "config": CONFIG})

    def do_DELETE(self):
        return self._json({"ok": True})

    def _chat(self, text):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def send(event, data):
            payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
            self.wfile.write(f"{len(payload):x}\r\n".encode() + payload + b"\r\n")
            self.wfile.flush()

        reminder = {"id": 19, "title": "给妈妈打电话", "note": "", "kind": "notify", "at": at(1, 19, 0),
                    "repeat": None, "repeat_text": "", "next_fire_at": at(1, 19, 0),
                    "require_confirm": True, "status": "active"}
        time.sleep(0.4)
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
