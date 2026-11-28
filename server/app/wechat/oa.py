"""服务号接口。客服消息只有企业主体已认证的服务号能调。"""

from .client import oa_app

# 客服消息窗口相关错误码
ERR_OUT_OF_TIME = 45015  # 超过 48 小时
ERR_OUT_OF_COUNT = 45047  # 超过下发条数
ERR_NOT_FOLLOWING = 43004  # 用户没关注
WINDOW_ERRORS = {ERR_OUT_OF_TIME, ERR_OUT_OF_COUNT, ERR_NOT_FOLLOWING}


async def send_text(openid: str, content: str, *, ai: bool = True) -> dict:
    body = {"touser": openid, "msgtype": "text", "text": {"content": content}}
    if ai:
        # 2025-11 起：消息下方显示「内容由第三方AI生成」
        body["aimsgcontext"] = {"is_ai_msg": 1}
    return await oa_app().call("POST", "/cgi-bin/message/custom/send", body=body)


async def send_typing(openid: str) -> None:
    await oa_app().call("POST", "/cgi-bin/message/custom/typing", body={"touser": openid, "command": "Typing"})


async def user_info(openid: str) -> dict:
    """绑定了开放平台时返回里带 unionid。"""
    return await oa_app().call("GET", "/cgi-bin/user/info", params={"openid": openid, "lang": "zh_CN"})


async def get_media(media_id: str) -> tuple[bytes, str]:
    """下载用户发来的图片、语音等临时素材（3 天内有效）。"""
    return await oa_app().get_bytes("/cgi-bin/media/get", {"media_id": media_id})


async def create_menu(menu: dict) -> dict:
    return await oa_app().call("POST", "/cgi-bin/menu/create", body=menu)


def miniprogram_link(text: str, *, mp_appid: str, path: str, fallback_url: str) -> str:
    """客服消息文本里的小程序链接。小程序必须已和服务号关联。"""
    return (
        f'<a href="{fallback_url}" data-miniprogram-appid="{mp_appid}" '
        f'data-miniprogram-path="{path}">{text}</a>'
    )
