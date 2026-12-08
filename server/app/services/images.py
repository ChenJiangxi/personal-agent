"""做图：调 OpenAI 兼容的 /images/generations，结果存成附件，聊天里出图片卡片。"""

import base64
import logging
from datetime import timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Attachment, User
from ..timeutil import utcnow

log = logging.getLogger(__name__)
PREFIX = "生成-"


class ImageError(Exception):
    pass


def available() -> bool:
    st = get_settings()
    return bool(st.image_base_url and st.image_api_key and st.image_model)


async def create(s: AsyncSession, user: User, prompt: str, shape: str = "square") -> Attachment:
    from .. import media
    from . import usage

    st = get_settings()
    if not available():
        raise ImageError("做图还没开通（服务端没配 IMAGE_*）")
    prompt = (prompt or "").strip()
    if len(prompt) < 4:
        raise ImageError("说说想要什么样的图")
    used = (
        await s.execute(
            select(func.count()).select_from(Attachment).where(
                Attachment.user_id == user.id, Attachment.name.like(f"{PREFIX}%"),
                Attachment.created_at >= utcnow() - timedelta(hours=24))
        )
    ).scalar_one()
    if used >= st.image_daily_max:
        raise ImageError(f"今天已经做了 {used} 张图，明天再来")
    size = {"portrait": st.image_size_portrait, "landscape": st.image_size_landscape}.get(shape, st.image_size)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as c:
            resp = await c.post(
                f"{st.image_base_url.rstrip('/')}/images/generations",
                json={"model": st.image_model, "prompt": prompt[:1000], "n": 1, "size": size},
                headers={"Authorization": f"Bearer {st.image_api_key}"},
            )
            data = resp.json()
            if resp.status_code != 200:
                msg = (data.get("error") or {}).get("message") if isinstance(data, dict) else ""
                raise ImageError(f"做图服务没成功：{(msg or resp.status_code)}"[:120])
            first = (data.get("data") or [{}])[0]
            if first.get("b64_json"):
                raw = base64.b64decode(first["b64_json"])
            elif first.get("url"):
                img = await c.get(first["url"])
                img.raise_for_status()
                raw = img.content
            else:
                raise ImageError("做图服务没返回图片")
    except ImageError:
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("做图失败 user=%s：%s", user.id, e.__class__.__name__)
        raise ImageError("做图服务暂时连不上，稍后再试") from e
    await usage.add(s, user, 1)
    try:
        att = await media.save(s, user.id, f"{PREFIX}{utcnow():%Y%m%d%H%M%S}.png", raw, "image/png", kind="image")
    except media.MediaSafetyError as e:
        raise ImageError(str(e)) from None
    att.text = f"（生成的图片）{prompt[:500]}"
    await s.flush()
    return att
