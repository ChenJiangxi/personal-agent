"""OpenAI 兼容的 /chat/completions 流式客户端（DeepSeek、通义、混元等都兼容）。

stream() 逐个产出：
  {"type": "delta", "text": "..."}                       回复文字片段
  {"type": "final", "content": "...", "tool_calls": [...]}  结束时一次
tool_calls 形如 [{"id", "name", "arguments"(原始 JSON 字符串)}]
"""

import json
import logging
from collections.abc import AsyncIterator

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)

_client: httpx.AsyncClient | None = None


class LLMError(Exception):
    pass


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        s = get_settings()
        _client = httpx.AsyncClient(
            base_url=s.llm_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {s.llm_api_key}"},
            timeout=httpx.Timeout(s.llm_timeout, connect=10.0),
        )
    return _client


async def close() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def stream(messages: list[dict], tools: list[dict] | None = None, model: str | None = None) -> AsyncIterator[dict]:
    s = get_settings()
    body: dict = {
        "model": model or s.llm_model,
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
    usage: dict = {}
    calls: dict[int, dict] = {}
    async with client().stream("POST", "/chat/completions", json=body) as resp:
        if resp.status_code != 200:
            detail = (await resp.aread()).decode("utf-8", "replace")[:500]
            raise LLMError(f"模型接口 HTTP {resp.status_code}: {detail}")
        async for line in resp.aiter_lines():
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
    yield {"type": "final", "content": "".join(content), "tool_calls": tool_calls, "usage": usage}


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
