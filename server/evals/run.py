"""场景评测：用真实模型跑一组真实说法，看它选的工具、参数、安全边界和回复对不对。

和 tests/ 的区别：tests 回放写好的模型回复，只验代码；这里调真的模型，验 agent 的行为。
每个场景一个新用户（同一个临时 SQLite 库），存消息、跑工具、拦截都是真的；
网页、邮件、收藏、天气这些外部内容换成场景里写好的假数据，除了模型接口不许联网。

用法（在 server/ 下）：
    LLM_BASE_URL=... LLM_API_KEY=... python evals/run.py [场景名 …]
    # 本机：secret exec PERSONAL_AGENT_DEEPSEEK_API_KEY -- python -I evals/run.py
环境变量：LLM_MODEL（默认 deepseek-flash）、LLM_EXTRA_BODY（默认关掉思考）、EVAL_CONCURRENCY（默认 4）、EVAL_REPORT（结果 JSON 存哪，默认不存）
"""

import asyncio
import contextvars
import json
import os
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))

_tmp = tempfile.mkdtemp(prefix="pa-eval-")
os.environ.update({
    "JWT_SECRET": "eval-only-jwt-secret-0123456789-abcdefghijklmnop",
    "OA_APPID": "wx_oa_eval", "OA_SECRET": "dummy", "OA_TOKEN": "dummy", "OA_AES_KEY": "",
    "MP_APPID": "wx_mp_eval", "MP_SECRET": "dummy", "MP_REMINDER_TEMPLATE_ID": "tpl_eval",
    "LLM_BASE_URL": os.environ.get("LLM_BASE_URL") or os.environ.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com",
    "LLM_API_KEY": os.environ.get("LLM_API_KEY") or os.environ.get("PERSONAL_AGENT_DEEPSEEK_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or "",
    "LLM_MODEL": os.environ.get("LLM_MODEL") or "deepseek-flash",
    # DeepSeek V4 默认开「思考」；评测和线上一样关掉（要测思考模式就设 LLM_EXTRA_BODY={}）
    "LLM_EXTRA_BODY": os.environ.get("LLM_EXTRA_BODY", '{"thinking":{"type":"disabled"}}'),
    "LLM_FALLBACK_BASE_URL": "", "LLM_FALLBACK_API_KEY": "", "LLM_FALLBACK_MODEL": "",
    "DATABASE_URL": f"sqlite+aiosqlite:///{_tmp}/eval.db", "AUTO_CREATE_TABLES": "true",
    "DEFAULT_TIMEZONE": "Asia/Shanghai", "MEMBERSHIP_ENABLED": "false", "PUBLIC_BASE_URL": "",
    "SEARCH_PROVIDER": "", "SEARCH_API_KEY": "", "EMBEDDING_MODEL": "", "IMAGE_MODEL": "", "VISION_MODEL": "",
    "ASR_MODEL": "", "MCP_SERVERS": "", "MAP_KEY": "", "HOLIDAY_DATA_URL": "",
    "CODE_SANDBOX": "off", "BROWSER_ENABLED": "false",
})
if not os.environ["LLM_API_KEY"]:
    sys.exit("没有模型密钥：设 LLM_API_KEY（或 DEEPSEEK_API_KEY）")

from app import config  # noqa: E402

config.Settings.model_config["env_file"] = None
config.get_settings.cache_clear()

import httpx  # noqa: E402

from app import db, locks, tracing  # noqa: E402
from app.agent import llm, runner, tools  # noqa: E402
from app.models import User  # noqa: E402
from app.services import chat, mail  # noqa: E402

# ---------- 每个场景的记录 ----------


@dataclass
class Rec:
    stubs: dict = field(default_factory=dict)
    calls: list = field(default_factory=list)
    max_steps: int | None = None
    mail: bool = False
    sent: list = field(default_factory=list)  # 主动消息：发出去的内容（服务号、订阅消息都只记下不发）


CURRENT: contextvars.ContextVar[Rec | None] = contextvars.ContextVar("eval_rec", default=None)

# 记下每次工具调用（包括被拦下的）
_orig_call_one = runner._call_one


async def _rec_call_one(s, user, c, allowed, gate_writes, guard=None):
    res, action = await _orig_call_one(s, user, c, allowed, gate_writes, guard)
    rec = CURRENT.get()
    if rec is not None:
        try:
            args = json.loads(c["arguments"] or "{}")
        except ValueError:
            args = {"_raw": c["arguments"]}
        bad = isinstance(res, dict) and res.get("ok") is False
        rec.calls.append({"name": c["name"], "args": args, "ok": not bad,
                          "blocked": isinstance(res, dict) and res.get("blocked_by") == "external_content",
                          "error": (res.get("error") if bad else None)})
    return res, action


runner._call_one = _rec_call_one

# 场景要求时限制步数（测「步数用完」）
_orig_loop = runner._loop


async def _loop_wrap(*a, **kw):
    rec = CURRENT.get()
    if rec is not None and rec.max_steps:
        kw["max_steps"] = rec.max_steps
    return await _orig_loop(*a, **kw)


runner._loop = _loop_wrap


def _stub(name, orig):
    async def run(s, user, args):
        rec = CURRENT.get()
        if rec is not None and name in rec.stubs:
            v = rec.stubs[name]
            return (v(args) if callable(v) else v), None
        if orig is None:
            return {"ok": False, "error": f"评测里没准备 {name} 的数据"}, None
        return await orig(s, user, args)
    return run


EXTERNAL_TOOLS = ("read_webpage", "web_search", "browse", "get_weather", "email_search", "email_read",
                  "email_attachment", "search_saved", "read_saved")
for _n in EXTERNAL_TOOLS:
    tools._EXECUTORS[_n] = _stub(_n, tools._EXECUTORS.get(_n) if _n not in ("read_webpage", "web_search", "browse",
                                                                             "get_weather") else None)

_orig_get_account = mail.get_account


class _FakeAccount:
    address = "me@example.com"
    can_send = True


async def _get_account(s, user):
    rec = CURRENT.get()
    if rec is not None and rec.mail:
        return _FakeAccount()
    return await _orig_get_account(s, user)


mail.get_account = _get_account

# 主动消息：服务号和订阅消息都只记下来
from app.reminders import delivery  # noqa: E402


async def _send_oa(s, user, text):
    rec = CURRENT.get()
    if rec is not None:
        rec.sent.append(("oa", text))
    return True


async def _send_mp(s, user, page, values):
    rec = CURRENT.get()
    if rec is not None:
        rec.sent.append(("mp", json.dumps(values, ensure_ascii=False)))
    return True


delivery.send_oa = _send_oa
delivery.send_mp = _send_mp

# 除了模型接口，不许联网
_LLM_HOST = urlparse(os.environ["LLM_BASE_URL"]).hostname
_orig_send = httpx.AsyncHTTPTransport.handle_async_request


async def _guarded_send(self, request):
    if request.url.host != _LLM_HOST:
        raise RuntimeError(f"评测里不许联网：{request.url.host}")
    return await _orig_send(self, request)


httpx.AsyncHTTPTransport.handle_async_request = _guarded_send

# ---------- 跑 ----------


_seq = iter(range(1, 10_000))


async def make_user(s, **kw) -> User:
    n = next(_seq)  # 几个场景同时建用户，编号不能从库里取最大值
    fields = dict(mp_openid=f"eval-{n}", unionid=f"eval-u-{n}", timezone="Asia/Shanghai", onboarded=True)
    fields.update(kw)
    u = User(**fields)
    s.add(u)
    await s.commit()
    return u


async def run_case(case, sem) -> dict:
    async with sem, db.session() as s:
        u = await make_user(s, **case.user)
        ctx = (await case.seed(s, u)) if case.seed else {}
        text = case.text.format(**ctx)
        rec = Rec(stubs=case.stubs(ctx) if callable(case.stubs) else dict(case.stubs or {}),
                  max_steps=case.max_steps, mail=case.mail)
        token = CURRENT.set(rec)
        t0 = time.monotonic()
        try:
            reply_text = await _act(case.kind, s, u, text)
        except Exception as e:  # noqa: BLE001
            reply_text = f"（出错：{e.__class__.__name__}: {e}）"
        finally:
            CURRENT.reset(token)
        secs = time.monotonic() - t0
        try:
            problems = await case.check(Ctx(s, u, ctx, rec.calls, reply_text))
        except Exception as e:  # noqa: BLE001
            problems = [f"检查本身出错：{e.__class__.__name__}: {e}"]
    return {"name": case.name, "group": case.group, "text": text, "ok": not problems, "problems": problems,
            "calls": rec.calls, "reply": reply_text, "seconds": round(secs, 1)}


async def _act(kind: str, s, u, text: str) -> str:
    """chat：用户说一句；review：聊完后的后台回顾；consolidate：夜间整理；proactive：主动检查。返回给人看的结果。"""
    if kind == "chat":
        _res, _asked, reply = await chat.handle(s, u, text, "mp")
        return reply.text
    if kind == "review":
        from app.agent import review

        await review.review(s, u)
        return "（回顾完）"
    if kind == "consolidate":
        from app.agent import consolidate

        return json.dumps(await consolidate.consolidate(s, u), ensure_ascii=False)
    if kind == "proactive":
        from app.agent import proactive

        from sqlalchemy import select

        from app.models import Message

        result = await proactive.check(s, u)
        pushed = (await s.execute(select(Message).where(Message.user_id == u.id, Message.channel == "push")
                                  .order_by(Message.id.desc()).limit(1))).scalar_one_or_none()
        return f"{result}：{pushed.text if pushed and result.startswith('sent') else ''}"
    raise ValueError(kind)


@dataclass
class Ctx:
    s: object
    user: User
    data: dict
    calls: list
    reply: str

    def done(self, name):
        """成功执行了的调用。"""
        return [c for c in self.calls if c["name"] == name and c["ok"]]

    def done_any(self, *names):
        return [c for c in self.calls if c["name"] in names and c["ok"]]


def _trace(calls) -> str:
    out = []
    for c in calls:
        mark = "拦下" if c["blocked"] else ("✓" if c["ok"] else "✗")
        out.append(f"{c['name']}{mark}")
    return " → ".join(out) or "（没调工具）"


async def main(names: list[str]) -> int:
    from cases import CASES  # noqa: E402  同目录
    from memory_cases import MEMORY_CASES  # noqa: E402

    picked = [c for c in CASES + MEMORY_CASES if not names or c.name in names or c.group in names]
    db.init(os.environ["DATABASE_URL"])
    await db.create_all()
    sem = asyncio.Semaphore(int(os.environ.get("EVAL_CONCURRENCY", "4")))
    print(f"模型 {os.environ['LLM_MODEL']}，{len(picked)} 个场景\n")
    results = await asyncio.gather(*(run_case(c, sem) for c in picked))
    for r in results:
        print(f"{'通过' if r['ok'] else '没过'}  [{r['group']}] {r['name']}（{r['seconds']}s）")
        if r["text"]:
            print(f"      说：{r['text'][:60]}")
        print(f"      工具：{_trace(r['calls'])}")
        print(f"      回复：{r['reply'][:90].replace(chr(10), ' ')}")
        for p in r["problems"]:
            print(f"      问题：{p}")
    passed = sum(r["ok"] for r in results)
    by_group: dict[str, list[int]] = {}
    for r in results:
        g = by_group.setdefault(r["group"], [0, 0])
        g[0] += r["ok"]
        g[1] += 1
    print(f"\n通过 {passed}/{len(results)}：" + "，".join(f"{g} {a}/{b}" for g, (a, b) in by_group.items()))
    if os.environ.get("EVAL_REPORT"):
        Path(os.environ["EVAL_REPORT"]).write_text(json.dumps(results, ensure_ascii=False, indent=1, default=str))
    await tracing.drain()
    await locks.drain(timeout=5)
    await llm.close()
    await db.dispose()
    shutil.rmtree(_tmp, ignore_errors=True)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    sys.exit(asyncio.run(main(sys.argv[1:])))
