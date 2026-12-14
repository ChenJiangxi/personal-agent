"""小程序「消息推送」：目前只收虚拟支付的发货和退款通知。

后台「开发管理 → 消息推送」：URL 填 https://域名/wechat/mp，数据格式选 JSON（XML 也能收），
加解密方式选安全模式，Token 和 EncodingAESKey 与 MP_PUSH_TOKEN、MP_PUSH_AES_KEY 一致。
回包 ErrCode=0 微信才算发货成功；处理不了回非 0，微信会重推。
"""

import json
import logging

from defusedxml import ElementTree
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from .. import db, media
from ..config import get_settings
from ..services import membership
from . import crypto

log = logging.getLogger(__name__)
router = APIRouter()


def _xml_to_dict(node) -> dict:
    """带嵌套的 XML 转 dict（发货通知里 WeChatPayInfo、GoodsInfo 是子节点）。"""
    out = {}
    for child in node:
        out[child.tag] = _xml_to_dict(child) if len(child) else (child.text or "")
    return out


def _parse(raw: str) -> dict:
    raw = raw.strip()
    if raw.startswith("{"):
        return json.loads(raw)
    return _xml_to_dict(ElementTree.fromstring(raw))


def _reply(is_json: bool, ok: bool) -> Response:
    code, msg = (0, "success") if ok else (1, "retry")
    if is_json:
        return JSONResponse({"ErrCode": code, "ErrMsg": msg})
    return Response(f"<xml><ErrCode>{code}</ErrCode><ErrMsg><![CDATA[{msg}]]></ErrMsg></xml>",
                    media_type="application/xml")


@router.get("/wechat/mp")
async def verify(signature: str = "", timestamp: str = "", nonce: str = "", echostr: str = ""):
    """后台保存消息推送配置时的校验。"""
    token = get_settings().mp_push_token
    if not token or not crypto.check_signature(token, signature, timestamp, nonce):
        raise HTTPException(403, "bad signature")
    return PlainTextResponse(echostr)


@router.post("/wechat/mp")
async def receive(request: Request):
    st = get_settings()
    q = request.query_params
    if not crypto.check_signature(st.mp_push_token, q.get("signature", ""), q.get("timestamp", ""), q.get("nonce", "")):
        raise HTTPException(403, "bad signature")
    if not crypto.fresh(q.get("timestamp", "")):
        raise HTTPException(403, "stale")
    # 明文推送的签名不覆盖消息内容：没配 EncodingAESKey 或者发来明文，一律拒收
    if not st.mp_push_aes_key or q.get("encrypt_type") != "aes":
        raise HTTPException(403, "plaintext push not accepted")
    raw = (await request.body()).decode("utf-8", "replace")
    is_json = raw.lstrip().startswith("{")
    try:
        outer = _parse(raw)
        if q.get("encrypt_type") == "aes":
            msg = _parse(crypto.decrypt(
                token=st.mp_push_token, aes_key=st.mp_push_aes_key, appid=st.mp_appid,
                encrypt=outer.get("Encrypt", ""), msg_signature=q.get("msg_signature", ""),
                timestamp=q.get("timestamp", ""), nonce=q.get("nonce", ""),
            ))
        else:
            msg = outer
    except Exception as e:  # noqa: BLE001
        log.warning("小程序消息推送解析失败：%s", e)
        raise HTTPException(400, "bad message") from None

    event = msg.get("Event", "")
    try:
        async with db.session() as s:
            if event == "xpay_goods_deliver_notify":
                ok = await membership.on_deliver_notify(s, msg)
            elif event == "xpay_refund_notify":
                ok = await membership.on_refund_notify(s, msg)
            elif event == "wxa_media_check":
                ok = await media.handle_media_check_result(s, msg)
            else:
                ok = True  # 别的推送先不处理
    except Exception:  # noqa: BLE001
        log.exception("处理小程序推送 %s 出错", event)
        ok = False
    return _reply(is_json, ok)
