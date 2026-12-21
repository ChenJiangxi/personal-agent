"""看图：用支持图片输入的模型（OpenAI 兼容 image_url 格式）把图片变成文字。"""

import base64

import httpx

from ..config import get_settings

PROMPT = (
    "这是用户在微信里发给私人助理的一张图片。请用中文：\n"
    "1. 一句话说明这是什么（通知、聊天截图、票据、快递短信、海报、名片、体检单、饭菜照片……）；\n"
    "2. 完整抄出图片里的文字，保留原有分行；\n"
    "3. 列出「可以替用户办的事」，每行一件，格式「类型｜要点」，类型只用这些：\n"
    "   提醒（要做的事 + 具体日期时间）｜记账（花了多少、在哪、什么类目）｜固定支出（会员、账单：金额 + 扣费日）｜"
    "联系人（姓名 + 电话 + 地址）｜取件码（快递公司 + 取件码 + 地点）｜日程（活动 + 时间 + 地点）｜"
    "健康（体检、化验指标、饮食）｜清单（要买、要带的东西）\n"
    "没有的项就不写。不要编造图片里没有的内容；日期没写年份就照原样写，不要猜。"
)


class VisionUnavailable(Exception):
    pass


async def describe(data: bytes, mime: str) -> str:
    return await ask(data, mime, PROMPT)


def available() -> bool:
    return bool(get_settings().vision_model)


async def ask(data: bytes, mime: str, prompt: str, timeout: float = 90.0) -> str:
    """看图并按 prompt 回答（体检单抄指标、饭菜估热量这类要结构化输出的也走这里）。"""
    st = get_settings()
    if not st.vision_model:
        raise VisionUnavailable()
    base = (st.vision_base_url or st.llm_base_url).rstrip("/")
    key = st.vision_api_key or st.llm_api_key
    url = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    from . import llm

    body = {
        # 识图和聊天用同一家服务（没单独配 VISION_BASE_URL）时，带上同样的开关（如 DeepSeek 关掉「思考」）
        **({} if st.vision_base_url else llm._extra("primary")),
        "model": st.vision_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": url}},
                ],
            }
        ],
        "temperature": 0.1,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as c:
        resp = await c.post(f"{base}/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
    if resp.status_code != 200:
        raise RuntimeError(f"看图模型 HTTP {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        raise RuntimeError("看图模型未返回有效结果")
    return ((choices[0].get("message") or {}).get("content") or "").strip()
