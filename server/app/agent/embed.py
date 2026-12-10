"""向量化：OpenAI 兼容的 /embeddings。没配置时返回 None，检索退回只用关键词。"""

import logging

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)


def available() -> bool:
    return bool(get_settings().embedding_model)


async def embed(texts: list[str]) -> list[list[float]] | None:
    st = get_settings()
    if not st.embedding_model or not texts:
        return None
    base = (st.embedding_base_url or st.llm_base_url).rstrip("/")
    key = st.embedding_api_key or st.llm_api_key
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=5.0)) as c:
            resp = await c.post(
                f"{base}/embeddings",
                json={"model": st.embedding_model, "input": [t[:2000] for t in texts],
                      **({"dimensions": st.embedding_dimensions} if st.embedding_dimensions else {})},
                headers={"Authorization": f"Bearer {key}"},
            )
        data = resp.json()["data"]
        return [d["embedding"] for d in sorted(data, key=lambda d: d.get("index", 0))]
    except Exception as e:  # noqa: BLE001
        log.warning("向量化失败，退回关键词检索：%s", e)
        return None


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0
