"""微信服务端接口的公共部分：access_token 缓存和带重试的调用。

服务号和小程序各有一套 appid/secret，token 分开缓存。
用 stable_token 接口：多个进程同时取不会互相把对方的 token 顶掉。
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass

import httpx

log = logging.getLogger(__name__)

API_BASE = "https://api.weixin.qq.com"
# token 过期或被刷新时的错误码，遇到就强制刷新再试一次
_TOKEN_ERRORS = {40001, 40014, 42001}

_http: httpx.AsyncClient | None = None


def http() -> httpx.AsyncClient:
    global _http
    if _http is None:
        _http = httpx.AsyncClient(base_url=API_BASE, timeout=httpx.Timeout(15.0, connect=5.0))
    return _http


async def close() -> None:
    global _http
    if _http is not None:
        await _http.aclose()
        _http = None


class WeChatAPIError(Exception):
    def __init__(self, errcode: int, errmsg: str, path: str = ""):
        super().__init__(f"{path} errcode={errcode} errmsg={errmsg}")
        self.errcode = errcode
        self.errmsg = errmsg


@dataclass
class App:
    appid: str
    secret: str
    _token: str = ""
    _expires_at: float = 0.0

    def __post_init__(self):
        self._lock = asyncio.Lock()

    async def token(self, force: bool = False) -> str:
        async with self._lock:
            if not force and self._token and time.time() < self._expires_at - 300:
                return self._token
            resp = await http().post(
                "/cgi-bin/stable_token",
                content=_dumps(
                    {
                        "grant_type": "client_credential",
                        "appid": self.appid,
                        "secret": self.secret,
                        "force_refresh": force,
                    }
                ),
                headers={"Content-Type": "application/json"},
            )
            data = resp.json()
            if "access_token" not in data:
                raise WeChatAPIError(data.get("errcode", -1), data.get("errmsg", "no token"), "stable_token")
            self._token = data["access_token"]
            self._expires_at = time.time() + int(data.get("expires_in", 7200))
            return self._token

    async def call(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None) -> dict:
        """调用需要 access_token 的接口；errcode 非 0 时抛 WeChatAPIError。"""
        for attempt in (0, 1):
            q = dict(params or {})
            q["access_token"] = await self.token(force=attempt == 1)
            if body is None:
                resp = await http().request(method, path, params=q)
            else:
                resp = await http().request(
                    method, path, params=q, content=_dumps(body), headers={"Content-Type": "application/json"}
                )
            data = _json(resp)
            code = int(data.get("errcode", 0) or 0)
            if code in _TOKEN_ERRORS and attempt == 0:
                log.warning("access_token 失效，刷新后重试 %s", path)
                continue
            if code != 0:
                raise WeChatAPIError(code, data.get("errmsg", ""), path)
            return data
        raise WeChatAPIError(-1, "unreachable", path)

    async def get_bytes(self, path: str, params: dict) -> tuple[bytes, str]:
        """下载素材类接口，返回 (内容, Content-Type)。access_token 过期时自动刷新重试一次。"""
        for attempt in (0, 1):
            q = dict(params)
            q["access_token"] = await self.token(force=attempt == 1)
            resp = await http().get(path, params=q)
            ctype = resp.headers.get("content-type", "")
            if "json" in ctype or "text/plain" in ctype:
                data = _json(resp)
                code = int(data.get("errcode", -1) or -1)
                if code in _TOKEN_ERRORS and attempt == 0:
                    log.warning("access_token 失效，刷新后重试下载 %s", path)
                    continue
                raise WeChatAPIError(code, data.get("errmsg", ""), path)
            return resp.content, ctype
        raise WeChatAPIError(-1, "unreachable", path)


def _dumps(body: dict) -> bytes:
    # 微信要求中文原样传 UTF-8，不能是 \uXXXX 转义
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def _json(resp: httpx.Response) -> dict:
    try:
        return resp.json()
    except ValueError:
        return {"errcode": -1, "errmsg": f"HTTP {resp.status_code} 非 JSON 响应"}


_apps: dict[str, App] = {}


def oa_app() -> App:
    from ..config import get_settings

    s = get_settings()
    if "oa" not in _apps:
        _apps["oa"] = App(s.oa_appid, s.oa_secret)
    return _apps["oa"]


def mp_app() -> App:
    from ..config import get_settings

    s = get_settings()
    if "mp" not in _apps:
        _apps["mp"] = App(s.mp_appid, s.mp_secret)
    return _apps["mp"]
