"""看图：用支持图片输入的模型（OpenAI 兼容 image_url 格式）把图片变成文字。"""

import base64

import httpx

from ..config import get_settings

PROMPT = (
    "这是用户在微信里发给私人助理的一张图片。请用中文：\n"
    "1. 一句话说明这是什么（通知、聊天截图、票据、海报、照片……）；\n"
    "2. 完整抄出图片里的文字，保留原有分行；\n"
    "3. 单独列出其中的日期、时间、地点、金额，以及需要用户去做的事。\n"
    "没有的项就不写。不要编造图片里没有的内容。"
)


class VisionUnavailable(Exception):
    pass


async def describe(data: bytes, mime: str) -> str:
    st = get_settings()
    if not st.vision_model:
        raise VisionUnavailable()
    base = (st.vision_base_url or st.llm_base_url).rstrip("/")
    key = st.vision_api_key or st.llm_api_key
    url = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    body = {
        "model": st.vision_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {"type": "image_url", "image_url": {"url": url}},
                ],
            }
        ],
        "temperature": 0.1,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as c:
        resp = await c.post(f"{base}/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
    if resp.status_code != 200:
        raise RuntimeError(f"看图模型 HTTP {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    return (data["choices"][0]["message"].get("content") or "").strip()
