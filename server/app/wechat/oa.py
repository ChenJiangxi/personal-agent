"""服务号接口。客服消息只有企业主体已认证的服务号能调。"""

from .client import _TOKEN_ERRORS, WeChatAPIError, _json, http, oa_app

# 客服消息窗口相关错误码
ERR_OUT_OF_TIME = 45015  # 超过 48 小时
ERR_OUT_OF_COUNT = 45047  # 超过下发条数
ERR_NOT_FOLLOWING = 43004  # 用户没关注
WINDOW_ERRORS = {ERR_OUT_OF_TIME, ERR_OUT_OF_COUNT, ERR_NOT_FOLLOWING}


async def send_text(openid: str, content: str, *, ai: bool = False) -> dict:
    body = {"touser": openid, "msgtype": "text", "text": {"content": content}}
    if ai:
        # 2025-11 起：消息下方显示「内容由第三方AI生成」
        body["aimsgcontext"] = {"is_ai_msg": 1}
    return await oa_app().call("POST", "/cgi-bin/message/custom/send", body=body)


async def send_image(openid: str, media_id: str) -> dict:
    body = {"touser": openid, "msgtype": "image", "image": {"media_id": media_id}}
    return await oa_app().call("POST", "/cgi-bin/message/custom/send", body=body)


async def upload_image(data: bytes, filename: str) -> str:
    """上传临时图片素材（3 天内有效），返回 media_id。按后缀自动区分 image/gif 与 image/png。"""
    app, path = oa_app(), "/cgi-bin/media/upload"
    mime = "image/gif" if filename.lower().endswith(".gif") else "image/png"
    for attempt in (0, 1):
        token = await app.token(force=attempt == 1)
        resp = await http().post(path, params={"access_token": token, "type": "image"},
                                 files={"media": (filename, data, mime)})
        res = _json(resp)
        code = int(res.get("errcode", 0) or 0)
        if code in _TOKEN_ERRORS and attempt == 0:
            continue
        if code or not res.get("media_id"):
            raise WeChatAPIError(code or -1, res.get("errmsg", "没有返回 media_id"), path)
        return res["media_id"]
    raise WeChatAPIError(-1, "unreachable", path)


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


async def delete_menu() -> dict:
    return await oa_app().call("GET", "/cgi-bin/menu/delete")


def miniprogram_link(text: str, *, mp_appid: str, path: str, fallback_url: str) -> str:
    """客服消息文本里的小程序链接。小程序必须已和服务号关联。"""
    return (
        f'<a href="{fallback_url}" data-miniprogram-appid="{mp_appid}" '
        f'data-miniprogram-path="{path}">{text}</a>'
    )
