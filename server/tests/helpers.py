"""测试里用的小工具（不是 fixture）。"""

import json
from pathlib import Path

import httpx

SERVER_DIR = Path(__file__).resolve().parents[1]


async def reload(s, obj):
    """别的会话（提醒引擎、接口）改过之后，从库里重新读这一行。"""
    await s.commit()  # 结束本会话的读事务，才看得到别的会话提交的东西
    return await s.get(type(obj), obj.id, populate_existing=True)


# ---------- 假的大模型：OpenAI 兼容 /chat/completions 的流式回复 ----------

def _sse(chunks: list[dict]) -> str:
    return "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks) + "data: [DONE]\n\n"


def tool_call_reply(name: str, args: dict, call_id: str = "call_1") -> str:
    """模型这一步要调一个工具。参数故意拆成两段发，和真实服务商一样边生成边发。"""
    raw = json.dumps(args, ensure_ascii=False)
    half = len(raw) // 2
    return _sse([
        {"choices": [{"index": 0, "delta": {"tool_calls": [
            {"index": 0, "id": call_id, "type": "function", "function": {"name": name, "arguments": raw[:half]}}]}}]},
        {"choices": [{"index": 0, "delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": raw[half:]}}]}}]},
    ])


def text_reply(*parts: str) -> str:
    """模型这一步只说话。"""
    return _sse([{"choices": [{"index": 0, "delta": {"content": p}}]} for p in parts])


class FakeLLM:
    """按顺序回放事先写好的回复，记下每次请求的 JSON。多出来的调用回 500，测试会因此失败。"""

    def __init__(self):
        self.replies: list[str] = []
        self.requests: list[dict] = []

    def script(self, *replies: str) -> None:
        self.replies.extend(replies)

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions"), request.url
        self.requests.append(json.loads(request.content))
        if not self.replies:
            return httpx.Response(500, text="FakeLLM：没有准备更多的回复")
        return httpx.Response(200, text=self.replies.pop(0), headers={"content-type": "text/event-stream"})
