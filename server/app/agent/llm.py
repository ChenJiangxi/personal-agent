"""OpenAI 兼容的 /chat/completions 流式客户端（DeepSeek、通义、混元等都兼容）。

可以配一家备用服务（LLM_FALLBACK_*）：主用出错（连不上、超时、限流、5xx、返回错误）且还没吐出文字时，
同一个请求马上换备用再发一次；主用连续失败 3 次就先停用 5 分钟，期间直接走备用，之后再试主用。
每次调用记进当前这次运行的全链路记录（tracing.py）。

stream() 逐个产出：
  {"type": "delta", "text": "..."}                       回复文字片段
  {"type": "final", "content": "...", "tool_calls": [...]}  结束时一次
tool_calls 形如 [{"id", "name", "arguments"(原始 JSON 字符串)}]
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)

_clients: dict[str, httpx.AsyncClient] = {}

# 主用服务连续失败几次就先停用它一会儿，这段时间直接走备用；过了时间再先试主用（成功就恢复）
TRIP_AFTER = 3
COOL_DOWN = 300
_health: dict[str, dict] = {"primary": {"fails": 0, "open_until": 0.0}, "fallback": {"fails": 0, "open_until": 0.0}}


class LLMError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


# 请求本身有问题（上下文太长、内容被拦、工具定义不对）：换一家多半也一样，不算服务商故障、不切换
REQUEST_FAULTS = {400, 404, 413, 422}


def _conf(provider: str) -> tuple[str, str]:
    s = get_settings()
    if provider == "fallback":
        return s.llm_fallback_base_url, s.llm_fallback_api_key
    return s.llm_base_url, s.llm_api_key


def has_fallback() -> bool:
    s = get_settings()
    return bool(s.llm_fallback_base_url and s.llm_fallback_api_key and s.llm_fallback_model)


def client(provider: str = "primary") -> httpx.AsyncClient:
    c = _clients.get(provider)
    if c is None:
        s = get_settings()
        base, key = _conf(provider)
        c = httpx.AsyncClient(
            base_url=base.rstrip("/"),
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(s.llm_timeout, connect=10.0),
        )
        _clients[provider] = c
    return c


async def close() -> None:
    for c in list(_clients.values()):
        await c.aclose()
    _clients.clear()


def _order() -> list[str]:
    if not has_fallback():
        return ["primary"]
    if _health["primary"]["open_until"] > time.time():
        return ["fallback", "primary"]
    return ["primary", "fallback"]


_extra_cache: dict[str, dict] = {}


def _extra(provider: str) -> dict:
    """LLM_EXTRA_BODY / LLM_FALLBACK_EXTRA_BODY：原样并进请求的 JSON。写错了就当没写，记一条日志。"""
    if provider not in _extra_cache:
        s = get_settings()
        raw = (s.llm_fallback_extra_body if provider == "fallback" else s.llm_extra_body).strip()
        try:
            val = json.loads(raw) if raw else {}
        except ValueError:
            log.error("%s 不是合法的 JSON，先不加", "LLM_FALLBACK_EXTRA_BODY" if provider == "fallback" else "LLM_EXTRA_BODY")
            val = {}
        _extra_cache[provider] = val if isinstance(val, dict) else {}
    return _extra_cache[provider]


def _model_for(provider: str, model: str | None) -> str:
    """调用方给的是主用服务的模型名；换到备用时换成备用的模型（便宜模型对应备用的便宜模型）。"""
    s = get_settings()
    if provider == "primary":
        return model or s.llm_model
    if model and model == s.review_model and s.llm_fallback_cheap_model:
        return s.llm_fallback_cheap_model
    return s.llm_fallback_model


def _mark(provider: str, ok: bool) -> None:
    h = _health[provider]
    if ok:
        h["fails"], h["open_until"] = 0, 0.0
        return
    h["fails"] += 1
    if h["fails"] >= TRIP_AFTER and provider == "primary" and has_fallback():
        if h["open_until"] <= time.time():
            log.warning("主用模型服务连续失败 %s 次，%s 秒内先走备用", h["fails"], COOL_DOWN)
        h["open_until"] = time.time() + COOL_DOWN


def status() -> dict:
    """给「它会做的事」页和排查用：现在走哪家。"""
    open_ = _health["primary"]["open_until"] > time.time()
    return {"fallback_configured": has_fallback(), "using": "fallback" if open_ else "primary",
            "primary_fails": _health["primary"]["fails"]}


async def stream(messages: list[dict], tools: list[dict] | None = None, model: str | None = None) -> AsyncIterator[dict]:
    """依次试主用、备用（主用被停用时反过来）。已经吐出文字以后再出错就不换了（换了会重复说一遍），直接报错。"""
    from .. import tracing

    order = _order()
    for i, provider in enumerate(order):
        name = _model_for(provider, model)
        t0 = time.monotonic()
        started = False
        try:
            async for ev in _stream_one(provider, name, messages, tools):
                if ev["type"] == "delta":
                    started = True
                elif ev["type"] == "final":
                    u = ev.get("usage") or {}
                    # 命中缓存的输入：DeepSeek 给 prompt_cache_hit_tokens，OpenAI 格式给 prompt_tokens_details.cached_tokens
                    cached = u.get("prompt_cache_hit_tokens") or (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
                    tracing.add_llm(name, provider, True, int((time.monotonic() - t0) * 1000),
                                    int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0),
                                    tokens_cached=int(cached))
                    ev["provider"] = provider
                yield ev
            _mark(provider, True)
            return
        except (LLMError, httpx.HTTPError, ValueError) as e:
            status = getattr(e, "status", None)
            reason = f"{e.__class__.__name__}: {str(e)[:200]}"
            tracing.add_llm(name, provider, False, int((time.monotonic() - t0) * 1000), detail=reason)
            if status in REQUEST_FAULTS:
                raise LLMError(reason, status) from e  # 不怪服务商：不计失败、不换
            _mark(provider, False)  # 连不上、超时、限流（429）、5xx、余额或密钥问题（401/402/403）、流里报错
            if started or i == len(order) - 1:
                raise LLMError(reason, status) from e
            log.warning("模型服务 %s 出错（%s），换 %s 再试", provider, reason[:120], order[i + 1])


async def _stream_one(provider: str, model: str, messages: list[dict], tools: list[dict] | None) -> AsyncIterator[dict]:
    s = get_settings()
    body: dict = {
        **_extra(provider),
        "model": model,
        "messages": messages,
        "temperature": s.llm_temperature,
        "stream": True,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    if s.llm_stream_usage:
        body["stream_options"] = {"include_usage": True}

    content: list[str] = []
    reasoning: list[str] = []  # 开着「思考」时的思考过程：不给用户看，但同一轮带工具时要原样传回去（DeepSeek 不传回报 400）
    usage: dict = {}
    calls: dict[int, dict] = {}
    # httpx 的超时只管「多久没收到数据」：服务商排队或故障时一直发保活行，一次调用能挂十几分钟。
    # 这里再管两样：多久没出第一个字（AuraMate 遇到过 DeepSeek 返回 200 后只发保活行，用户干等了 73 秒）、总时长
    t0 = time.monotonic()
    first_by, deadline = t0 + s.llm_first_token_timeout, t0 + s.llm_total_timeout
    got = False
    async with client(provider).stream("POST", "/chat/completions", json=body) as resp:
        if resp.status_code != 200:
            detail = (await resp.aread()).decode("utf-8", "replace")[:500]
            raise LLMError(f"模型接口 HTTP {resp.status_code}: {detail}", resp.status_code)
        lines = resp.aiter_lines().__aiter__()
        while True:
            limit = (deadline if got else min(first_by, deadline)) - time.monotonic()
            try:
                line = await asyncio.wait_for(lines.__anext__(), timeout=max(limit, 0.01))
            except StopAsyncIteration:
                break
            except TimeoutError:
                if got:
                    raise LLMError(f"模型 {s.llm_total_timeout:g} 秒没回完") from None
                raise LLMError(f"模型 {s.llm_first_token_timeout} 秒没出第一个字") from None
            line = line.strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if chunk.get("error"):
                raise LLMError(str(chunk["error"]))
            if chunk.get("usage"):
                usage = chunk["usage"]
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content") or delta.get("reasoning_content") or delta.get("tool_calls"):
                    got = True
                if delta.get("reasoning_content"):
                    reasoning.append(delta["reasoning_content"])
                text = delta.get("content")
                if text:
                    content.append(text)
                    yield {"type": "delta", "text": text}
                for tc in delta.get("tool_calls") or []:
                    slot = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "arguments": ""})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["arguments"] += fn["arguments"]
    tool_calls = [c for _, c in sorted(calls.items()) if c["name"]]
    for i, c in enumerate(tool_calls):
        c["id"] = c["id"] or f"call_{i}"
    yield {"type": "final", "content": "".join(content), "tool_calls": tool_calls, "usage": usage,
           "reasoning": "".join(reasoning)}


def cheap_model() -> str:
    """后台回顾、整理、主动检查用的模型。"""
    s = get_settings()
    return s.review_model or s.llm_model


async def complete(messages: list[dict], model: str | None = None) -> str:
    """不带工具、只要最终文字。"""
    text = ""
    async for ev in stream(messages, model=model):
        if ev["type"] == "final":
            text = ev["content"]
    return text.strip()
