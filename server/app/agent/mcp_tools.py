"""接外部 MCP 服务（Model Context Protocol，一种让模型调用外部工具服务的通用协议）。

配置 MCP_SERVERS（JSON 数组）：
    [{"name": "amap", "url": "https://mcp.amap.com/mcp?key=...", "read_only": true},
     {"name": "home", "url": "https://mcp.example.com/mcp", "headers": {"X-User": "{user_id}"}}]

- 只支持 Streamable HTTP 传输；不在服务器上起子进程。
- 工具名变成 mcp_<服务名>_<工具名>（最长 64 字符），和内置工具一起给模型。
- read_only 的服务：后台任务、定时内容也能用，不用确认。
  其余服务：每次调用都要先出确认卡片，用户点头才执行，因为它可能替用户对外办事。
- 全体用户共用同一组服务：只接公共服务（地图、车票、快递查询），
  或者能按 headers 里的 {user_id} 区分用户的自家服务。
- 启动时拉一次工具列表，之后每 10 分钟刷新；某个服务连不上就先跳过它。
"""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field

from ..config import get_settings

log = logging.getLogger(__name__)

REFRESH_SEC = 600
CONNECT_TIMEOUT = 15
CALL_TIMEOUT = 60
RESULT_MAX = 4000


@dataclass
class Server:
    name: str
    url: str
    headers: dict = field(default_factory=dict)
    read_only: bool = False


@dataclass
class _Tool:
    server: Server
    remote_name: str
    schema: dict


_tools: dict[str, _Tool] = {}
_last_refresh = 0.0
_refresh_lock = asyncio.Lock()


def servers() -> list[Server]:
    raw = (get_settings().mcp_servers or "").strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError:
        log.error("MCP_SERVERS 不是合法的 JSON，先不接 MCP")
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and it.get("name") and it.get("url"):
            out.append(Server(name=str(it["name"]), url=str(it["url"]), headers=dict(it.get("headers") or {}),
                              read_only=bool(it.get("read_only"))))
    return out


def _client():
    try:  # 新版 SDK 改了名字
        from mcp.client.streamable_http import streamable_http_client as c
    except ImportError:
        from mcp.client.streamable_http import streamablehttp_client as c
    return c


async def _with_session(server: Server, user_id: int | None, fn):
    from mcp import ClientSession

    headers = {k: str(v).replace("{user_id}", str(user_id or 0)) for k, v in server.headers.items()}
    connect = _client()
    http = None
    try:
        cm = connect(server.url, headers=headers)
    except TypeError:  # 新版 SDK（2.x）不收 headers，要自己传客户端；2.x 用的是 httpx2
        try:
            import httpx2 as _http
        except ImportError:
            import httpx as _http

        http = _http.AsyncClient(headers=headers, timeout=CALL_TIMEOUT)
        cm = connect(server.url, http_client=http)
    try:
        async with cm as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await fn(session)
    finally:
        if http is not None:
            await http.aclose()


def _field(obj, new: str, old: str):
    """SDK 2.x 把字段改成了下划线写法（input_schema、is_error、structured_content），1.x 是驼峰：两种都认。"""
    v = getattr(obj, new, None)
    return v if v is not None else getattr(obj, old, None)


def _safe_name(server: str, tool: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_-]", "_", f"mcp_{server}_{tool}")
    return name[:64]


def _clean_schema(schema: dict | None) -> dict:
    schema = dict(schema or {})
    schema.pop("$schema", None)
    if schema.get("type") != "object":
        schema = {"type": "object", "properties": {}}
    schema.setdefault("properties", {})
    return schema


async def refresh(force: bool = False) -> None:
    """重新拉各服务的工具列表。连不上的服务保留上次的结果。"""
    global _last_refresh
    cfg = servers()
    if not cfg:
        _tools.clear()
        return
    async with _refresh_lock:
        if not force and time.monotonic() - _last_refresh < REFRESH_SEC:
            return
        _last_refresh = time.monotonic()
        fresh: dict[str, _Tool] = {}
        for server in cfg:
            try:
                listed = await asyncio.wait_for(_with_session(server, None, lambda s: s.list_tools()), CONNECT_TIMEOUT)
            except Exception as e:  # noqa: BLE001
                log.warning("MCP 服务 %s 连不上，先用上次的工具列表：%s", server.name, e)
                fresh.update({k: v for k, v in _tools.items() if v.server.name == server.name})
                continue
            for t in listed.tools:
                name = _safe_name(server.name, t.name)
                if name in fresh:
                    log.warning("MCP 工具名冲突，跳过：%s", name)
                    continue
                desc = (t.description or t.name).strip()[:1000]
                fresh[name] = _Tool(server, t.name, {
                    "type": "function",
                    "function": {"name": name, "description": f"（外部服务 {server.name}）{desc}",
                                 "parameters": _clean_schema(_field(t, "input_schema", "inputSchema"))},
                })
            log.info("MCP 服务 %s：%s 个工具", server.name, len(listed.tools))
        _tools.clear()
        _tools.update(fresh)


def defs(read_only: bool = False) -> list[dict]:
    return [t.schema for t in _tools.values() if t.server.read_only or not read_only]


def known(name: str) -> bool:
    return name in _tools


def is_read_only(name: str) -> bool:
    t = _tools.get(name)
    return bool(t and t.server.read_only)


def server_of(name: str) -> str:
    t = _tools.get(name)
    return t.server.name if t else ""


def prompt_note() -> str:
    """给系统提示用：接了哪些外部服务、哪些要先确认。没接就返回空。"""
    ro = sorted({t.server.name for t in _tools.values() if t.server.read_only})
    rw = sorted({t.server.name for t in _tools.values() if not t.server.read_only})
    lines = []
    if ro:
        lines.append(f"- 可以直接用来查信息：{'、'.join(ro)}")
    if rw:
        lines.append(f"- 会替用户对外办事，必须先用 propose_actions 列出来、用户点头才执行：{'、'.join(rw)}")
    return "\n".join(lines)


def _render(result) -> str:
    parts = []
    for c in result.content or []:
        kind = getattr(c, "type", "")
        if kind == "text":
            parts.append(c.text)
        elif kind == "resource":
            res = getattr(c, "resource", None)
            parts.append(getattr(res, "text", "") or f"[资源 {getattr(res, 'uri', '')}]")
        else:
            parts.append(f"[{kind or '其它'}内容，这里显示不了]")
    structured = _field(result, "structured_content", "structuredContent")
    if not parts and structured:
        parts.append(json.dumps(structured, ensure_ascii=False))
    text = "\n".join(p for p in parts if p)
    return text if len(text) <= RESULT_MAX else text[:RESULT_MAX] + "…（太长，已截断）"


async def call(user_id: int, name: str, args: dict) -> dict:
    t = _tools.get(name)
    if t is None:
        return {"ok": False, "error": f"没有 {name} 这个工具"}
    try:
        result = await asyncio.wait_for(
            _with_session(t.server, user_id, lambda s: s.call_tool(t.remote_name, args)), CALL_TIMEOUT
        )
    except TimeoutError:
        return {"ok": False, "error": f"外部服务 {t.server.name} 超时没回"}
    except Exception as e:  # noqa: BLE001
        log.warning("MCP 调用 %s 失败：%s", name, e)
        return {"ok": False, "error": f"外部服务 {t.server.name} 出错：{e.__class__.__name__}"}
    text = _render(result)
    if _field(result, "is_error", "isError"):
        return {"ok": False, "error": text or "外部服务返回了错误"}
    return {"ok": True, "result": text or "（没有返回内容）"}
