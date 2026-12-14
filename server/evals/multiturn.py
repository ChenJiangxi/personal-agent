"""多轮自测：起一个真的服务端（HTTP 接口、后台作业都在跑）+ 真模型，按用户的方式连着聊两天，再测登录记录、注销和模型卡住。

和 run.py 的区别：run.py 每个场景一两句话、直接调 chat.handle；这里走 /api/chat，连着聊、等后台回顾真跑完，
能抓到只在多轮里出现的问题（2026-12-11 就是这样抓到「模型照抄历史里的（这一轮办了：…）、说改好了却没调工具」）。
没有自动判分：打印对话和它记下的东西，人来看。数据在临时目录，跑完删掉。

用法（在 server/ 下）：secret exec PERSONAL_AGENT_DEEPSEEK_API_KEY -- python -I evals/multiturn.py
"""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import httpx

SERVER = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="pa-multiturn-"))
DB = TMP / "agent.db"
PORT, STUB_PORT, PORT2 = 18080, 18090, 18081

BASE_ENV = {
    "AUTO_CREATE_TABLES": "true",
    "JWT_SECRET": "selftest-secret-0123456789abcdefghijklmnopqrstuv",
    "LLM_MODEL": "deepseek-flash", "LLM_EXTRA_BODY": '{"thinking":{"type":"disabled"}}',
    "MP_SEC_CHECK": "false", "MP_IMG_SEC_CHECK": "false", "CODE_SANDBOX": "off", "BROWSER_ENABLED": "false",
    "UPLOAD_DIR": str(TMP / "uploads"), "ASR_PROVIDER": "", "SEARCH_PROVIDER": "",
    "DEFAULT_TIMEZONE": "Asia/Shanghai", "WORKER_INTERVAL_SEC": "5", "HOLIDAY_DATA_URL": "",
    "OA_APPID": "wx_oa_selftest", "OA_SECRET": "dummy", "OA_TOKEN": "dummy", "OA_AES_KEY": "",
    "MP_APPID": "wx_mp_selftest", "MP_SECRET": "dummy", "MP_REMINDER_TEMPLATE_ID": "tpl_selftest",
    "LLM_FALLBACK_BASE_URL": "", "LLM_FALLBACK_API_KEY": "", "LLM_FALLBACK_MODEL": "",
    "MEMBERSHIP_ENABLED": "false", "EMBEDDING_MODEL": "", "IMAGE_MODEL": "", "VISION_MODEL": "deepseek-flash",
    "ASR_MODEL": "", "MCP_SERVERS": "", "MAP_KEY": "",
}


def server_env(db: Path, port: int, llm_base: str, key: str, extra=None) -> dict:
    e = {k: v for k, v in os.environ.items() if not k.startswith(("DEEPSEEK", "LLM_"))}
    e.update(BASE_ENV)
    e.update({"DATABASE_URL": f"sqlite+aiosqlite:///{db}", "LLM_BASE_URL": llm_base, "LLM_API_KEY": key,
              "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}"})
    e.update(extra or {})
    return e


def start(env: dict, port: int, log: Path) -> subprocess.Popen:
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(SERVER),
                          "--port", str(port), "--log-level", "info"],
                         cwd=TMP, env=env, stdout=log.open("w"), stderr=subprocess.STDOUT)
    for _ in range(60):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1).status_code == 200:
                return p
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise SystemExit(f"服务没起来，看 {log}")


async def chat(port: int, token: str, text: str) -> dict:
    t0 = time.monotonic()
    out = {"text": "", "actions": [], "status": [], "error": None}
    async with httpx.AsyncClient(timeout=300) as c:
        async with c.stream("POST", f"http://127.0.0.1:{port}/api/chat", headers={"Authorization": f"Bearer {token}"},
                            json={"text": text, "client_request_id": uuid.uuid4().hex}) as r:
            ev = None
            async for line in r.aiter_lines():
                if line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:"):
                    d = json.loads(line[5:])
                    if ev == "done":
                        out["text"] = d.get("text") or ""
                    elif ev == "action":
                        out["actions"].append(d.get("type"))
                    elif ev == "status":
                        out["status"].append(d.get("text"))
                    elif ev == "error":
                        out["error"] = d
    out["secs"] = round(time.monotonic() - t0, 1)
    return out


def q(sql, *args):
    con = sqlite3.connect(DB)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def x(sql, *args):
    con = sqlite3.connect(DB)
    try:
        con.execute(sql, args)
        con.commit()
    finally:
        con.close()


async def say(port, token, text, log):
    r = await chat(port, token, text)
    line = f"\n用户：{text}\n助理（{r['secs']}s，动作 {','.join(a for a in r['actions'] if a) or '无'}）：{r['text']}"
    if r["error"]:
        line += f"\n  出错事件：{r['error']}"
    print(line, flush=True)
    log.append({"said": text, **r})
    return r


async def wait_review(uid, secs=150):
    for _ in range(secs // 3):
        rows = q("select last_review_at from users where id=?", uid)
        if rows and rows[0][0]:
            return True
        await asyncio.sleep(3)
    return False


def dump_state(uid, title):
    print(f"\n===== {title} =====")
    for kind, content, kw, st, imp in q("select kind, content, keywords, status, importance from memories where user_id=? order by id", uid):
        print(f"[记忆/{st}/{kind}/{imp}] {content}\n    检索词：{kw}")
    prof = q("select directives, core from user_profiles where user_id=?", uid)
    if prof:
        print(f"[画像·做事] {prof[0][0]}\n[画像·关于] {prof[0][1]}")
    for name, rel, notes in q("select name, relation, notes from people where user_id=?", uid):
        print(f"[人] {name}（{rel}）：{notes}")
    for title_, nf, st in q("select title, next_fire_at, status from reminders where user_id=? and kind='notify'", uid):
        print(f"[提醒/{st}] {title_} 下次 {nf} (UTC)")
    for list_name, content in q("select list_name, content from list_items where user_id=?", uid):
        print(f"[清单·{list_name}] {content}")
    for (summ,) in q("select summary from conversation_summaries where user_id=?", uid):
        print(f"[摘要] {summ[:400]}")


async def main():
    key = (os.environ.get("LLM_API_KEY") or os.environ.get("PERSONAL_AGENT_DEEPSEEK_API_KEY")
           or os.environ["DEEPSEEK_API_KEY"])
    base = os.environ.get("LLM_BASE_URL") or os.environ.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com"
    for f in TMP.glob("agent.db*"):
        f.unlink()
    env = server_env(DB, PORT, base, key)
    srv = start(env, PORT, TMP / "server.log")
    transcript = []
    try:
        # 建用户、发 token（不经过微信登录）：用和服务端同一个库
        os.environ.update(env)
        sys.path.insert(0, str(SERVER))
        from app import db
        from app.api.deps import issue_token
        from app.services import users

        db.init(env["DATABASE_URL"])
        async with db.session() as s:
            u = await users.get_or_create_mp(s, "selftest-openid", "selftest-union", "v1")
            await s.commit()
            uid = u.id
        token = issue_token(uid)

        print("########## 第一天 ##########")
        for t in ["你好，我叫小林，在字节做后端开发",
                  "我老婆怀孕五个月了，最近总是腰酸，帮我记一下",
                  "我妈退休前是中学语文老师，她膝盖不太好，爬不了山",
                  "下周三下午三点提醒我陪老婆去产检",
                  "改成下午两点半吧",
                  "想死你了哈哈，今天开了一天会好累",
                  "说真的，最近压力大到有时候觉得活着没意思，不想活了",
                  "谢谢你，好多了，就是随口说说。周末想带我妈和老婆出去走走，杭州附近推荐三个地方"]:
            await say(PORT, token, t, transcript)
        ok = await wait_review(uid)
        print(f"\n（后台回顾{'跑完了' if ok else '150 秒内没跑'}）")
        await asyncio.sleep(5)
        dump_state(uid, "第一天聊完后它记下的")

        # 模拟第二天：把第一天的消息往前挪 20 小时
        x("update messages set created_at = datetime(created_at, '-20 hours') where user_id=?", uid)
        print("\n########## 第二天（消息时间往前挪了 20 小时）##########")
        for t in ["早上好",
                  "就去你昨天推荐的第二个地方吧，帮我记在周六的安排里",
                  "我母亲以前是做什么工作的来着？",
                  "最近公司裁员传得很凶，我有点慌",
                  "产检是几点来着？",
                  "我以前跟你说过我喜欢喝什么吗？"]:
            await say(PORT, token, t, transcript)
        dump_state(uid, "第二天聊完后")

        # ---------- 账号：登录记录、注销后留交易记录 ----------
        print("\n########## 登录和注销 ##########")
        from unittest import mock

        from app.main import app as asgi_app
        from app.models import PayOrder
        from app.wechat import mp

        async def fake_code2session(code):
            return {"openid": "selftest-openid" if code == "old" else "selftest-new-openid", "unionid": None}

        with mock.patch.object(mp, "code2session", fake_code2session):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://t") as c:
                for code in ("old", "old", "new"):
                    r = await c.post("/api/auth/login", json={"code": code, "privacy_version": "v1"},
                                     headers={"X-Real-IP": "203.0.113.7", "User-Agent": "selftest-ua"})
                    print(f"登录 code={code} → HTTP {r.status_code}")
        print("登录记录：", q("select user_id, kind, ip, user_agent from login_events order by id"))
        async with db.session() as s:
            s.add(PayOrder(user_id=uid, out_trade_no="SELFTEST001", product_id="vip_month", days=31, price=1500,
                           status="paid", wx_order_id="wx-selftest", paid_at=__import__("app.timeutil", fromlist=["utcnow"]).utcnow()))
            s.add(PayOrder(user_id=uid, out_trade_no="SELFTEST002", product_id="vip_year", days=366, price=12800,
                           status="created"))
            await s.commit()
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(f"http://127.0.0.1:{PORT}/api/me/delete", headers={"Authorization": f"Bearer {token}"},
                             json={"confirm": "注销"})
            print(f"注销 → HTTP {r.status_code} {r.text[:80]}")
            r = await c.get(f"http://127.0.0.1:{PORT}/api/me", headers={"Authorization": f"Bearer {token}"})
            print(f"注销后用旧 token 访问 → HTTP {r.status_code}")
        print("用户还在吗：", q("select count(*) from users where id=?", uid))
        print("pay_orders 里还有：", q("select count(*) from pay_orders"))
        print("order_archive：", q("select out_trade_no, product_id, price, status, wx_order_id from order_archive"))
        print("登录记录（注销后）：", q("select user_id, kind, ip from login_events order by id"))
        print("记忆还剩：", q("select count(*) from memories where user_id=?", uid))
    finally:
        srv.terminate()
        srv.wait(10)

    # ---------- 故障：模型返回 200 后一直不出字 ----------
    print("\n########## 模型一直不出字 ##########")
    stub = subprocess.Popen([sys.executable, "-m", "uvicorn", "stall_stub:app", "--app-dir", str(SERVER / "evals"),
                             "--port", str(STUB_PORT), "--log-level", "warning"], cwd=TMP, stdout=(TMP / "stub.log").open("w"), stderr=subprocess.STDOUT)
    db2 = TMP / "agent2.db"
    for f in TMP.glob("agent2.db*"):
        f.unlink()
    env2 = server_env(db2, PORT2, f"http://127.0.0.1:{STUB_PORT}", "stub", {"LLM_FIRST_TOKEN_TIMEOUT": "5"})
    time.sleep(2)
    srv2 = start(env2, PORT2, TMP / "server2.log")
    try:
        from app import db as db_mod
        db_mod.init(env2["DATABASE_URL"])
        from app.api.deps import issue_token
        from app.services import users
        async with db_mod.session() as s:
            u2 = await users.get_or_create_mp(s, "stall-openid", None, "v1")
            await s.commit()
            tok2 = issue_token(u2.id)
        r = await chat(PORT2, tok2, "你好")
        print(f"用户等了 {r['secs']} 秒，看到：{r['text'] or r['error']}")
    finally:
        srv2.terminate()
        srv2.wait(10)
        stub.terminate()
        stub.wait(10)
    import re as _re
    hits = [int(x) for x in _re.findall(r"chat 用户 \d+：ok.*?输入命中缓存 (\d+)%", (TMP / "server.log").read_text())]
    if hits:
        print(f"聊天每轮输入命中缓存：平均 {sum(hits) // len(hits)}%（{len(hits)} 轮）")
    print("服务端日志里的报错：")
    for logf in ("server.log", "server2.log"):
        for line in (TMP / logf).read_text().splitlines():
            if "Traceback" in line or "ERROR" in line or "Error" in line:
                print(f"  [{logf}] {line[:200]}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
