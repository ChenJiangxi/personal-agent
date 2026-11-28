"""小程序接口：登录、订阅消息、内容安全检查。"""

import logging

from ..config import get_settings
from .client import WeChatAPIError, http, mp_app

log = logging.getLogger(__name__)

ERR_NO_SUBSCRIPTION = 43101  # 用户没有可用的订阅额度（拒绝或用完）


async def code2session(code: str) -> dict:
    """返回 openid、session_key，小程序绑定了开放平台时还有 unionid。"""
    s = get_settings()
    resp = await http().get(
        "/sns/jscode2session",
        params={"appid": s.mp_appid, "secret": s.mp_secret, "js_code": code, "grant_type": "authorization_code"},
    )
    data = resp.json()
    if int(data.get("errcode", 0) or 0) != 0 or "openid" not in data:
        raise WeChatAPIError(int(data.get("errcode", -1)), data.get("errmsg", ""), "jscode2session")
    return data


def _fit(key: str, value: str) -> str:
    """订阅消息各类字段的长度限制。"""
    limits = {"thing": 20, "phrase": 5, "name": 10, "character_string": 32, "letter": 32, "symbol": 5}
    for prefix, n in limits.items():
        if key.startswith(prefix):
            value = value.strip() or "-"
            return value if len(value) <= n else value[: n - 1] + "…"
    return value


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


async def msg_sec_check(openid: str, content: str) -> str:
    """返回 pass / review / risky。接口出错时放行并记日志，不挡住聊天。"""
    if not get_settings().mp_sec_check or not content.strip():
        return "pass"
    try:
        data = await mp_app().call(
            "POST",
            "/wxa/msg_sec_check",
            body={"content": content[:2500], "version": 2, "scene": 2, "openid": openid},
        )
    except Exception as e:  # noqa: BLE001
        log.warning("msg_sec_check 调用失败，放行：%s", e)
        return "pass"
    return (data.get("result") or {}).get("suggest", "pass")
