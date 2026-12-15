"""小程序接口：登录、订阅消息、内容安全检查。"""

import asyncio
import io
import logging
import re

from ..config import get_settings
from .client import WeChatAPIError, http, mp_app

log = logging.getLogger(__name__)

ERR_NO_SUBSCRIPTION = 43101  # 用户没有可用的订阅额度（拒绝或用完）


async def code2session(code: str) -> dict:
    """返回 openid、session_key，小程序绑定了开放平台时还有 unionid。"""
    s = get_settings()
    if not s.mp_appid or not s.mp_secret:
        raise WeChatAPIError(-1, "小程序密钥尚未配置", "jscode2session")
    resp = await http().get(
        "/sns/jscode2session",
        params={"appid": s.mp_appid, "secret": s.mp_secret, "js_code": code, "grant_type": "authorization_code"},
    )
    data = resp.json()
    if int(data.get("errcode", 0) or 0) != 0 or "openid" not in data:
        raise WeChatAPIError(int(data.get("errcode", -1)), data.get("errmsg", ""), "jscode2session")
    return data


def _fit(key: str, value: str) -> str:
    """订阅消息各类字段的长度限制（折叠换行与多余空白，避免 thing 字段触发微信 47003）。"""
    limits = {"thing": 20, "phrase": 5, "name": 10, "character_string": 32, "letter": 32, "symbol": 5}
    for prefix, n in limits.items():
        if key.startswith(prefix):
            clean = re.sub(r"\s+", " ", str(value or "")).strip() or "-"
            return clean if len(clean) <= n else clean[: n - 1] + "…"
    return str(value or "")


async def send_subscribe(openid: str, template_id: str, page: str, values: dict[str, str]) -> dict:
    """values 的键是模板字段名（如 thing1、time2）。"""
    s = get_settings()
    data = {k: {"value": _fit(k, v)} for k, v in values.items()}
    body = {
        "touser": openid,
        "template_id": template_id,
        "page": page,
        "data": data,
        "miniprogram_state": s.mp_state,
        "lang": "zh_CN",
    }
    return await mp_app().call("POST", "/cgi-bin/message/subscribe/send", body=body)


SEC_MAX_W, SEC_MAX_H, SEC_MAX_BYTES = 750, 1334, 1_000_000
SEC_MAX_PIXELS = 60_000_000


def _for_sec_check(data: bytes) -> bytes | None:
    """img_sec_check 只收 750×1334 以内、1MB 以内的 PNG/JPEG/GIF。手机照片、长截图、WebP 都超，
    直接送会报错被当成「检查不可用」拒掉；先缩成合规的 JPEG（只用于送检，原图照存）。打不开的返回 None。"""
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > SEC_MAX_PIXELS:
                return None  # 像素多到不正常（解码炸弹），不解码
            im.seek(0)  # 动图只检第一帧
            # JPEG 直接按缩小后的尺寸解码，大照片不必先解出原尺寸（能省几百 MB 内存）
            im.draft("RGB", (SEC_MAX_W * 2, SEC_MAX_H * 2))
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((SEC_MAX_W, SEC_MAX_H))
            for quality in (85, 70, 55, 40):
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=quality)
                if buf.tell() <= SEC_MAX_BYTES:
                    return buf.getvalue()
    except Exception as e:  # noqa: BLE001
        log.warning("图片转成送检格式失败：%s", e.__class__.__name__)
    return None


async def img_sec_check(data: bytes, mime: str = "image/jpeg") -> str:
    """图片安全检查：pass / risky / unavailable；默认不可用时不放行。"""
    st = get_settings()
    if not st.mp_img_sec_check:
        return "pass"
    if not st.mp_appid or not st.mp_secret:
        log.warning("img_sec_check 跳过：MP_APPID/MP_SECRET 尚未配置")
        return "unavailable"
    data = await asyncio.to_thread(_for_sec_check, data)
    if data is None:
        return "unavailable"
    mime = "image/jpeg"
    for attempt in (0, 1):
        try:
            token = await mp_app().token(force=attempt == 1)
            resp = await http().post(
                "/wxa/img_sec_check",
                params={"access_token": token},
                files={"media": ("image", data, (mime or "image/jpeg").split(";")[0])},
            )
            result = resp.json()
            code = int(result.get("errcode", 0) or 0)
            if code in {40001, 40014, 42001} and attempt == 0:
                continue
            if code == 87014:
                return "risky"
            if code != 0:
                raise WeChatAPIError(code, result.get("errmsg", ""), "img_sec_check")
            return "pass"
        except Exception as e:  # noqa: BLE001
            log.warning("img_sec_check 调用失败：%s", e)
            break
    return "unavailable"


SEC_CHUNK = 2500  # msg_sec_check 一次最多送这么多字
SEC_MAX_CHUNKS = 20  # 最多覆盖 50,000 字，避免长笔记/文档漏检
_SEC_RANK = {"pass": 0, "review": 1, "risky": 2}


async def msg_sec_check(openid: str, content: str, *, scene: int = 2) -> str:
    """微信文本内容安全 v2：返回 pass / review / risky / unavailable。
    scene: 1 资料（昵称/称呼等），2 评论/对话/待办/笔记，3 论坛，4 社交日志。"""
    st = get_settings()
    if not st.mp_sec_check or not (content or "").strip():
        return "pass"
    if not (st.mp_appid and st.mp_secret):
        log.warning("msg_sec_check 跳过：MP_APPID/MP_SECRET 尚未配置")
        return "unavailable"
    worst = "pass"
    had_error = False
    for i in range(0, min(len(content), SEC_CHUNK * SEC_MAX_CHUNKS), SEC_CHUNK):
        chunk = content[i:i + SEC_CHUNK].strip()
        if not chunk:
            continue
        try:
            data = await mp_app().call(
                "POST",
                "/wxa/msg_sec_check",
                body={"content": chunk, "version": 2, "scene": scene, "openid": openid},
            )
        except Exception as e:  # noqa: BLE001
            log.warning("msg_sec_check 调用失败：%s", e)
            had_error = True
            continue
        suggest = ((data.get("result") or {}).get("suggest") or "pass").lower()
        if _SEC_RANK.get(suggest, 0) > _SEC_RANK[worst]:
            worst = suggest
        if worst == "risky":
            break
    if worst == "pass" and had_error:
        return "unavailable"
    return worst


async def media_check_async(openid: str, media_url: str, *, media_type: int = 2, scene: int = 2) -> str | None:
    """微信多媒体内容安全异步接口 v2（/wxa/media_check_async）。
    media_type: 1 音频，2 图片。返回 trace_id（用于 /wechat/mp wxa_media_check 回调关联）；未启用或失败返回 None。"""
    st = get_settings()
    if not st.mp_img_sec_check or not st.mp_media_check_async:
        return None
    if not (st.mp_appid and st.mp_secret and openid and media_url):
        return None
    try:
        data = await mp_app().call(
            "POST",
            "/wxa/media_check_async",
            body={
                "media_url": media_url,
                "media_type": media_type,
                "version": 2,
                "scene": scene,
                "openid": openid,
            },
        )
        trace_id = str(data.get("trace_id") or "").strip()
        return trace_id or None
    except Exception as e:  # noqa: BLE001
        log.warning("media_check_async 调用失败：%s", e)
        return None
