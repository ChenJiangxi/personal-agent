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

from .. import db, media, voice
from ..config import get_settings, remember_oa_username
from ..locks import spawn, user_lock
from ..models import Occurrence, Reminder, User
from ..reminders import delivery
from ..services import chat, safety, users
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
    if not crypto.fresh(q.get("timestamp", "")):
        raise HTTPException(403, "stale")
    # 配了 EncodingAESKey（安全模式）就只收加密消息：明文的签名不覆盖消息内容，可被伪造
    if st.oa_aes_key and q.get("encrypt_type") != "aes":
        raise HTTPException(403, "plaintext not accepted")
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

    remember_oa_username(msg.get("ToUserName", ""))
    key = msg.get("MsgId") or f"{msg.get('FromUserName')}:{msg.get('CreateTime')}:{msg.get('Event', '')}"
    if _first_seen(key):
        spawn(handle(msg), name=f"oa:{key}")
    return PlainTextResponse("success")


async def handle(msg: dict[str, str]) -> None:
    openid = msg.get("FromUserName", "")
    mtype = msg.get("MsgType", "")
    async with db.session() as s:
        if mtype == "event" and (msg.get("Event") or "").lower() == "unsubscribe":
            existing = (await s.execute(select(User).where(User.oa_openid == openid))).scalar_one_or_none()
            if existing is not None:
                existing.oa_subscribed = False
                await s.commit()
            return
        user = await users.get_or_create_oa(s, openid)
        await s.commit()
        async with user_lock(user.id):
            await s.refresh(user)
            if mtype == "event":
                await _event(s, user, msg)
                return
            # 用户发消息：打开 48 小时窗口
            user.oa_subscribed = True
            delivery.open_window(user)
            await s.commit()
            try:
                await oa.send_typing(openid)
            except Exception:  # noqa: BLE001
                pass

            from ..services import membership, stickers, tutorial, usage

            if mtype in ("voice", "image"):
                if await usage.over_limit(s, user):
                    await delivery.send_oa(
                        s, user, "今天我们聊得有点多了，我先歇一下，明天继续。设好的提醒照常会准时叫你。", ai=False
                    )
                    await s.commit()
                    return
                if await membership.quota_used_up(s, user):
                    await delivery.send_oa(s, user, membership.limit_text(user), ai=False)
                    await s.commit()
                    return

            text, atts, hint = None, [], None
            if mtype == "text":
                text = msg.get("Content", "").strip()
            elif mtype == "voice":
                text, hint = await _voice_text(msg)
            elif mtype == "image":
                try:
                    att = await _save_image(s, user, msg)
                except media.MediaSafetyError as e:
                    att, hint = None, str(e)
                if att is None and hint is None:
                    hint = "这张图没收到，再发一次？"
                elif att is not None:
                    atts, text = [att], ""
            elif mtype == "link":
                text = f"[分享链接] {msg.get('Title', '')}\n{msg.get('Description', '')}\n{msg.get('Url', '')}".strip()
            elif mtype == "location":
                await _set_location(s, user, msg)
                return
            else:
                hint = "这种消息我还看不了，发文字、语音、图片或链接给我吧。"
            if hint or (not text and not atts):
                await delivery.send_oa(s, user, hint or "没听清，再说一次？", ai=False)
                await s.commit()
                return

            # 上手教程的口令（带柴上岗 / 跳过 / 跳过教程）直接回，不进模型、不算条数
            cmd = tutorial.command(user, text) if mtype == "text" else None
            if cmd:
                await delivery.send_oa(s, user, cmd, ai=False)
                await s.commit()
                return
            check_text = "\n".join([text or ""] + [a.text for a in atts if a.text]).strip()
            in_ok, in_reason = await safety.check_text(user, check_text, scene=2)
            if not in_ok:
                msg_block = safety.UNAVAILABLE_INPUT if in_reason == "wechat_unavailable" else safety.BLOCKED_CHAT_INPUT
                await delivery.send_oa(s, user, msg_block, ai=False)
                await s.commit()
                return
            result, _asked, reply = await chat.handle(s, user, text, "oa", attachments=atts)
            safe_reply, replaced = await safety.sanitize_ai_output(user, reply.text, scene=2)
            if replaced:
                await chat.replace_reply(s, reply, safe_reply)
                result.actions = []
            more = delivery.mp_link("在小程序里看全文", "pages/chat/index")
            suffix = ""
            # 帮家人设的提醒要在小程序里转发卡片，服务号回复里给一个直达入口
            for a in result.actions:
                if a.get("type") == "proposal_created":
                    prop = a["proposal"]
                    lines = [f"{i + 1}. {it['label']}" for i, it in enumerate(prop["items"])]
                    suffix += "\n\n" + "\n".join(lines) + "\n回「好」就都办，回「不用」就算了，也可以说只办第几项。"
                if a.get("type") == "invite_created":
                    inv = a["invite"]
                    suffix += "\n" + delivery.mp_link(
                        f"点这里把卡片发给{inv['for_label']}", f"pages/invite/index?token={inv['token']}"
                    )
                # 文档和目标在服务号里看不全，给一个直达小程序的入口
                if a.get("type") == "doc_saved":
                    suffix += "\n" + delivery.mp_link(f"打开「{a['doc']['title'][:20]}」", f"pages/doc/index?id={a['doc']['id']}")
                if a.get("type") == "goal_created":
                    suffix += "\n" + delivery.mp_link("看完整计划", f"pages/goal/index?id={a['goal']['id']}")
                if a.get("type") == "image_created":
                    suffix += "\n" + delivery.mp_link("点这里看图，长按可以转发", "pages/chat/index")
                if a.get("type") == "item_saved":
                    suffix += "\n" + delivery.mp_link("看收藏", f"pages/saved/detail?id={a['item']['id']}")
            # 到点时服务号窗口已经关了、也没有订阅额度：现在就说，别让用户以为设好了就一定会收到
            if any((a.get("reminder") or {}).get("delivery") == "none" for a in result.actions):
                suffix += ("\n\n⚠️ 这条到点时我可能发不到你这里：微信只让服务号在你发消息后 48 小时内回你。"
                           "到点前随便跟我说句话就行，或者" + delivery.mp_link("在小程序里点「到点通知我」", "pages/board/index"))
            out = delivery.fit_oa(reply.text, more, suffix=suffix)
            sent = await delivery.send_oa(s, user, out, ai=False)
            await s.commit()  # 回复已经发出：先把计数存下，后面的可选消息出错不影响它
            if not sent or replaced:
                return
            try:
                sticker = next((a["key"] for a in result.actions if a.get("type") == "sticker"), None)
                if sticker:
                    await stickers.send_oa(s, user, sticker, min_left=2 if stickers.is_requested(text) else 4)
                    await s.commit()
                # 上手教程：这一步做到了就推下一步；第一次在服务号聊天时提一次教程
                before = user.oa_tutorial or 0
                nxt = tutorial.after_turn(user, text=text or "", actions=result.actions, had_image=bool(atts))
                await s.commit()
                if nxt and await delivery.send_oa(s, user, nxt, ai=False):
                    await s.commit()
                    if before == 4 and user.oa_tutorial == tutorial.DONE:
                        await stickers.send_oa(s, user, "party", min_left=2)
                        await s.commit()
            except Exception:  # noqa: BLE001  表情、教程都是锦上添花
                log.exception("服务号回复之后的表情或教程没发出去 user=%s", user.id)
                await s.rollback()


async def _event(s, user, msg: dict[str, str]) -> None:
    """关注、扫码、点菜单之后 1 分钟内可以下发 3 条客服消息。"""
    event = msg.get("Event", "").lower()
    if event == "unsubscribe":
        user.oa_subscribed = False
        await s.commit()
        return
    if event in ("subscribe", "scan"):
        user.oa_subscribed = True
        await s.commit()
        if event == "subscribe":
            from ..services import stickers, tutorial

            if not 1 <= (user.oa_tutorial or 0) <= 4:
                user.oa_tutorial = tutorial.OFFERED
                await s.commit()
            # 关注后 1 分钟内能发 3 条：①「我在」表情 ② 核心功能介绍（含邮箱/自动化/收藏等+小程序直达）③ 1 分钟上手引导菜单
            await stickers.send_now(user, "hello")
            await _send_now(user, tutorial.features_text(user, first=True))
            await _send_now(user, tutorial.offer_text(user, first=False))
        return
    if event == "click":
        # 菜单「查一查」：点一下就回一条文字，不调模型、不算条数
        from ..services import tutorial
        from . import menu_queries

        key = msg.get("EventKey", "")
        if key == "TODAY":
            await _send_now(user, await _today_text(s, user))
        elif key == "TODO":
            await _send_now(user, await menu_queries.todo_text(s, user))
        elif key == "BRIEFING":
            await _send_now(user, await menu_queries.briefing_text(s, user), ai=False)
        elif key == "MONEY":
            await _send_now(user, await menu_queries.money_text(s, user))
        elif key == "TUTORIAL":
            text = tutorial.command(user, tutorial.START)
            await s.commit()
            await _send_now(user, text)
        elif key == "INTRO":
            await _send_now(user, tutorial.features_text(user, first=False))


async def _send_now(user, text: str, *, ai: bool = False) -> None:
    """事件触发的短时窗口里发消息，不占 48 小时窗口的条数。菜单与欢迎语默认非 AI 生成。"""
    try:
        await oa.send_text(user.oa_openid, text, ai=ai)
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
    from ..services import people

    soon = await people.upcoming(s, user, within_days=14, limit=3)
    if soon:
        lines.append("最近的日子：")
        lines += [f"· {p.name}的{o['label']} {o['next_text']}（还有 {o['days_left']} 天）" for p, o in soon]
    if not lines:
        lines.append("现在没有提醒。想记点什么，直接发给我。")
    from . import menu_queries

    return menu_queries._with_link("\n".join(lines), delivery.mp_link("打开「今天」", "pages/board/index"))


async def _voice_text(msg: dict[str, str]) -> tuple[str | None, str | None]:
    """返回 (文字, 失败时给用户的提示)。"""
    recognized = (msg.get("Recognition") or "").strip()
    if recognized:
        return recognized, None
    if not voice.available():
        return None, "我还听不了语音，打字发我吧。"
    try:
        data, _ctype = await oa.get_media(msg.get("MediaId", ""))
        text = await voice.transcribe(data, msg.get("Format") or "amr")
    except Exception as e:  # noqa: BLE001
        log.warning("服务号语音识别失败：%s", e)
        return None, "这段语音没听清，再说一次或者打字给我？"
    return (text, None) if text else (None, "这段语音没听清，再说一次或者打字给我？")


async def _save_image(s, user, msg: dict[str, str]):
    try:
        data, ctype = await oa.get_media(msg.get("MediaId", ""))
    except Exception as e:  # noqa: BLE001
        log.warning("下载服务号图片失败：%s", e)
        return None
    mime = (ctype or "image/jpeg").split(";")[0]
    ext = {"image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}.get(mime, ".jpg")
    att = await media.save(s, user.id, f"图片{ext}", data, mime, kind="image", openid=user.mp_openid)
    await s.commit()  # 先落库释放 SQLite 写锁，避免慢速识图/抽取期间阻塞其他请求
    att.text = await media.extract(att)
    await s.commit()
    return att


async def _set_location(s, user, msg: dict[str, str]) -> None:
    """用户发来位置：记下坐标，查天气就按这里。"""
    try:
        user.lat, user.lon = float(msg.get("Location_X")), float(msg.get("Location_Y"))
    except (TypeError, ValueError):
        return
    label = (msg.get("Label") or "").strip()
    user.city = (label.split(" ")[0] or label)[:32] or user.city
    await s.commit()
    await delivery.send_oa(s, user, f"记下了，你在{label or '这附近'}。以后查天气就按这里。", ai=False)
    await s.commit()
