"""测试公共设施。

- 导入 app 之前先放好假的环境变量（全是占位值，不碰真的 .env 和密钥）。
- 每个测试一份新的临时 SQLite 库（按模型建表）。
- 一切对外的网络请求默认被拦下：要用到的（微信、模型）由各自的 fixture 换成假的。
- clock：把「现在」冻住，可以快进。
"""

import importlib
import os
import pkgutil
import sys
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

TEST_ENV = {
    "JWT_SECRET": "test-only-jwt-secret-0123456789-abcdefghijklmnop",
    "OA_APPID": "wx_oa_test", "OA_SECRET": "dummy", "OA_TOKEN": "dummy", "OA_AES_KEY": "",
    "MP_APPID": "wx_mp_test", "MP_SECRET": "dummy",
    "MP_SEC_CHECK": "false", "MP_IMG_SEC_CHECK": "false", "MP_MEDIA_CHECK_ASYNC": "false",
    "MP_REMINDER_TEMPLATE_ID": "tpl_test",
    "LLM_BASE_URL": "http://llm.test/v1", "LLM_API_KEY": "dummy", "LLM_MODEL": "test-model",
    "LLM_FALLBACK_BASE_URL": "", "LLM_FALLBACK_API_KEY": "", "LLM_FALLBACK_MODEL": "",
    "LLM_STREAM_USAGE": "false",
    "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
    "AUTO_CREATE_TABLES": "true",
    "DEFAULT_TIMEZONE": "Asia/Shanghai",
    "MEMBERSHIP_ENABLED": "false",
    "PUBLIC_BASE_URL": "",
    "SEARCH_PROVIDER": "", "SEARCH_API_KEY": "",
    "EMBEDDING_MODEL": "", "IMAGE_MODEL": "", "VISION_MODEL": "", "ASR_MODEL": "",
    "MCP_SERVERS": "", "MAP_KEY": "", "HOLIDAY_DATA_URL": "",
    "CODE_SANDBOX": "off", "BROWSER_ENABLED": "false",
}
os.environ.update(TEST_ENV)

from app import config  # noqa: E402

config.Settings.model_config["env_file"] = None  # 不读任何 .env
config.get_settings.cache_clear()


def _import_all_app_modules() -> None:
    """全部导入一遍，clock 才能把每个模块里 `from ..timeutil import utcnow` 拿到的引用都换掉。"""
    import app

    for m in pkgutil.walk_packages(app.__path__, "app."):
        importlib.import_module(m.name)


_import_all_app_modules()

from app import db, locks, timeutil, tracing  # noqa: E402
from app.agent import llm, registry  # noqa: E402
from app.models import User  # noqa: E402
from app.reminders import worker  # noqa: E402
from app.services import membership, stickers  # noqa: E402
from app.wechat import mp, oa  # noqa: E402

_REAL_UTCNOW = timeutil.utcnow
_REAL_NOW_LOCAL = timeutil.now_local


# ---------- 网络：默认全部拦下 ----------

@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(self, request):
        raise RuntimeError(f"测试里不许真的联网：{request.method} {request.url}")

    async def refuse_async(self, request):
        refuse(self, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse_async)


# ---------- 进程内的状态：每个测试清干净 ----------

@pytest.fixture(autouse=True)
def _reset_process_state():
    def clear():
        locks._user_locks.clear()
        membership._locks.clear()
        stickers._last.clear()
        worker._failures.clear()
        worker._model_inflight.clear()
        worker._model_sem = None
        registry._recent.clear()
        llm._clients.clear()
        for h in llm._health.values():
            h["fails"], h["open_until"] = 0, 0.0

    clear()
    yield
    clear()


@pytest.fixture
def settings(monkeypatch):
    """当前配置对象。测试里改配置用 monkeypatch.setattr(settings, "字段", 值)，测完自动还原。"""
    return config.get_settings()


# ---------- 数据库 ----------

@pytest.fixture
async def database(tmp_path, settings, monkeypatch):
    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    db.init(url)
    await db.create_all()
    yield url
    await tracing.drain()  # 全链路记录在后台任务里写库，关库前等它写完
    await locks.drain(timeout=5)
    await db.dispose()
    db._engine = None
    db._sessionmaker = None


@pytest.fixture
async def session(database):
    async with db.session() as s:
        yield s


async def make_user(s, **kw) -> User:
    from sqlalchemy import func, select

    n = ((await s.execute(select(func.max(User.id)))).scalar() or 0) + 1
    fields = dict(mp_openid=f"mp-openid-{n}", unionid=f"union-{n}", timezone="Asia/Shanghai", onboarded=True)
    fields.update(kw)
    u = User(**fields)
    s.add(u)
    await s.commit()
    return u


@pytest.fixture
async def user(session):
    return await make_user(session)


@pytest.fixture
def new_user(session):
    """new_user(**字段) 建一个用户并提交。"""

    async def make(**kw) -> User:
        return await make_user(session, **kw)

    return make


# ---------- 冻住的时钟 ----------

class Clock:
    def __init__(self, start: datetime):
        self.now = start

    def utcnow(self) -> datetime:
        return self.now

    def now_local(self, tz: str) -> datetime:
        return self.now.replace(tzinfo=UTC).astimezone(ZoneInfo(tz))

    def advance(self, **kw) -> datetime:
        self.now += timedelta(**kw)
        return self.now

    def set_local(self, text: str, tz: str = "Asia/Shanghai") -> datetime:
        """按用户时区设成某个时刻，如 "2026-12-10 12:00"。"""
        self.now = timeutil.local_to_utc(datetime.fromisoformat(text), tz)
        return self.now


@pytest.fixture
def clock(monkeypatch):
    """冻住「现在」（默认是真实的当前时刻，去掉微秒）。只换掉 app 代码里读时间的地方；
    数据库列的默认值（created_at）仍用真实时间。"""
    c = Clock(_REAL_UTCNOW().replace(microsecond=0))
    for name, mod in list(sys.modules.items()):
        if name != "app" and not name.startswith("app."):
            continue
        if getattr(mod, "utcnow", None) is _REAL_UTCNOW:
            monkeypatch.setattr(mod, "utcnow", c.utcnow)
        if getattr(mod, "now_local", None) is _REAL_NOW_LOCAL:
            monkeypatch.setattr(mod, "now_local", c.now_local)
    return c


# ---------- 假的微信 ----------

class FakeWeChat:
    """记下发出去的服务号客服消息和小程序订阅消息，不真的发。"""

    def __init__(self):
        self.oa_texts: list[tuple[str, str]] = []
        self.mp_msgs: list[dict] = []
        self.oa_images: list[tuple[str, str]] = []

    async def send_text(self, openid, content, *, ai=True):
        self.oa_texts.append((openid, content))
        return {"errcode": 0}

    async def send_image(self, openid, media_id):
        self.oa_images.append((openid, media_id))
        return {"errcode": 0}

    async def upload_image(self, data, filename):
        return f"media-{filename}"

    async def send_subscribe(self, openid, template_id, page, values):
        self.mp_msgs.append({"openid": openid, "template_id": template_id, "page": page, "values": values})
        return {"errcode": 0}

    async def code2session(self, code):
        # code 就当 openid 用，方便测试里指定「同一个微信号」
        return {"openid": f"mp-{code}", "unionid": f"union-{code}", "session_key": "sk"}


@pytest.fixture
def wechat(monkeypatch):
    fake = FakeWeChat()
    monkeypatch.setattr(oa, "send_text", fake.send_text)
    monkeypatch.setattr(oa, "send_image", fake.send_image)
    monkeypatch.setattr(oa, "upload_image", fake.upload_image)
    monkeypatch.setattr(mp, "send_subscribe", fake.send_subscribe)
    monkeypatch.setattr(mp, "code2session", fake.code2session)
    return fake


# ---------- 假的大模型 ----------

@pytest.fixture
async def fake_llm():
    """把模型客户端换成回放脚本的 MockTransport；用 fake_llm.script(...) 写好每一步的回复。"""
    from .helpers import FakeLLM

    fake = FakeLLM()
    st = config.get_settings()
    client = httpx.AsyncClient(base_url=st.llm_base_url, transport=httpx.MockTransport(fake.handler))
    llm._clients["primary"] = client
    yield fake
    await client.aclose()
