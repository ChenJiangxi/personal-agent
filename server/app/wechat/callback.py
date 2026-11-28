"""服务号消息回调。

微信要求 5 秒内响应，否则断开并重试，最多 3 次。模型来不及在 5 秒里答完，所以：
收到消息 → 立刻回 "success"（微信不再重试，也不给用户显示「暂时无法提供服务」）
→ 后台跑 agent → 用客服消息把回复发出去。
重试会带同一个 MsgId，靠它去重。
"""

import logging
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from .. import db
from ..config import get_settings
from ..locks import spawn, user_lock
from ..models import Occurrence, Reminder
from ..reminders import delivery
from ..services import chat, users
from ..timeutil import human_time
from . import crypto, oa

log = logging.getLogger(__name__)
router = APIRouter()

_seen: dict[str, float] = {}
_SEEN_TTL = 120


def _first_seen(key: str) -> bool:
    now = time.time()
    if len(_seen) > 5000:
        for k, t in list(_seen.items()):
            if now - t > _SEEN_TTL:
                del _seen[k]
    if key in _seen:
        return False
    _seen[key] = now
    return True


@router.get("/wechat/oa")
async def verify(signature: str = "", timestamp: str = "", nonce: str = "", echostr: str = ""):
    """后台「服务器配置」提交时的校验。"""
    if not crypto.check_signature(get_settings().oa_token, signature, timestamp, nonce):
        raise HTTPException(403, "bad signature")
    return PlainTextResponse(echostr)


@router.post("/wechat/oa")
async def receive(request: Request):
    st = get_settings()
    q = request.query_params
    if not crypto.check_signature(st.oa_token, q.get("signature", ""), q.get("timestamp", ""), q.get("nonce", "")):
        raise HTTPException(403, "bad signature")
    raw = await request.body()
    try:
        outer = crypto.parse_xml(raw)
        if q.get("encrypt_type") == "aes":
            xml = crypto.decrypt(
                token=st.oa_token,
                aes_key=st.oa_aes_key,
                appid=st.oa_appid,
                encrypt=outer.get("Encrypt", ""),
                msg_signature=q.get("msg_signature", ""),
                timestamp=q.get("timestamp", ""),
                nonce=q.get("nonce", ""),
            )
            msg = crypto.parse_xml(xml)
        else:
            msg = outer
    except Exception as e:  # noqa: BLE001
        log.warning("服务号消息解析失败：%s", e)
        raise HTTPException(400, "bad message") from None

    key = msg.get("MsgId") or f"{msg.get('FromUserName')}:{msg.get('CreateTime')}:{msg.get('Event', '')}"
    if _first_seen(key):
        spawn(handle(msg), name=f"oa:{key}")
    return PlainTextResponse("success")


async def handle(msg: dict[str, str]) -> None:
    openid = msg.get("FromUserName", "")
    mtype = msg.get("MsgType", "")
    async with db.session() as s:
        user = await users.get_or_create_oa(s, openid)
        await s.commit()
        async with user_lock(user.id):
            await s.refresh(user)
            if mtype == "event":
                await _event(s, user, msg)
                return
            text = None
            if mtype == "text":
                text = msg.get("Content", "").strip()
            elif mtype == "voice":
                # 新版推送里已经没有语音识别结果；有就用，没有就请用户打字
                text = (msg.get("Recognition") or "").strip() or None
            # 用户发消息：打开 48 小时窗口
            user.oa_subscribed = True
            delivery.open_window(user)
            await s.commit()
            if not text:
                hint = "我还听不了语音，打字发我吧。" if mtype == "voice" else "现在我只看得懂文字消息。"
                await delivery.send_oa(s, user, hint)
                await s.commit()
                return
            try:
                await oa.send_typing(openid)
            except Exception:  # noqa: BLE001
                pass
            _result, _asked, reply = await chat.handle(s, user, text, "oa")
            more = delivery.mp_link("在小程序里看全文", "pages/chat/index")
            await delivery.send_oa(s, user, delivery.fit_oa(reply.text, more))
            await s.commit()


async def _event(s, user, msg: dict[str, str]) -> None:
    """关注、扫码、点菜单之后 1 分钟内可以下发 3 条客服消息。"""
    st = get_settings()
    event = msg.get("Event", "").lower()
    if event == "unsubscribe":
        user.oa_subscribed = False
        await s.commit()
        return
    if event in ("subscribe", "scan"):
        user.oa_subscribed = True
        await s.commit()
        if event == "subscribe":
            board = delivery.mp_link("打开看板", "pages/board/index")
            await _send_now(
                user,
                f"我是{st.agent_name}。直接发消息告诉我要记什么、什么时候提醒你，比如「工作日早上 8:55 提醒我打卡」。"
                f"\n所有提醒都在这里：{board}",
            )
        return
    if event == "click" and msg.get("EventKey") == "TODAY":
        await _send_now(user, await _today_text(s, user))


async def _send_now(user, text: str) -> None:
    """事件触发的短时窗口里发消息，不占 48 小时窗口的条数。"""
    try:
        await oa.send_text(user.oa_openid, text)
    except Exception as e:  # noqa: BLE001
        log.warning("事件回复发送失败 user=%s：%s", user.id, e)


async def _today_text(s, user) -> str:
    pending = (
        await s.execute(
            select(Occurrence, Reminder)
            .join(Reminder, Reminder.id == Occurrence.reminder_id)
            .where(Occurrence.user_id == user.id, Occurrence.status == "sent")
            .order_by(Occurrence.scheduled_at)
        )
    ).all()
    upcoming = (
        await s.execute(
            select(Reminder)
            .where(Reminder.user_id == user.id, Reminder.status == "active")
            .order_by(Reminder.next_fire_at)
            .limit(8)
        )
    ).scalars().all()
    lines = []
    if pending:
        lines.append("待确认：")
        lines += [f"· {r.title}（{human_time(o.scheduled_at, user.timezone)}）" for o, r in pending]
    if upcoming:
        lines.append("接下来：")
        lines += [f"· {human_time(r.next_fire_at, user.timezone)} {r.title}" for r in upcoming]
    if not lines:
        lines.append("现在没有提醒。想记点什么，直接发给我。")
    lines.append(delivery.mp_link("打开看板", "pages/board/index"))
    return "\n".join(lines)
