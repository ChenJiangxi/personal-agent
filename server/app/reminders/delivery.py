"""把一条主动消息送到用户手上。

通道按顺序尝试：
1. 服务号客服消息：用户最近一次发消息后 48 小时内、且这段时间里发出不到 5 条
2. 小程序订阅消息：用户在小程序里攒下的一次性订阅额度
都不行就返回 None，由调用方记为未送达，用户下次打开看板时能看到。
"""

import contextvars
import logging
import re
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Message, Occurrence, Reminder, User
from ..services.users import credit_row
from ..timeutil import to_local, utcnow
from ..wechat import mp, oa
from ..wechat.client import WeChatAPIError

# 发送时碰到的是网络类错误（超时、断网），不是微信明确拒绝：提醒不能就此记成未送达，要让提醒引擎稍后重试
_net_error: contextvars.ContextVar[bool] = contextvars.ContextVar("pa_delivery_net_error", default=False)


class DeliveryNetworkError(Exception):
    pass

log = logging.getLogger(__name__)

WINDOW = timedelta(hours=48) - timedelta(minutes=5)  # 留 5 分钟余量
WINDOW_MAX = 5
OA_TEXT_LIMIT = 600  # 一条客服消息里放的字数上限（字节上限约 2048，中文按 3 字节算）


def window_left(user: User) -> int:
    """服务号窗口里还能发几条；0 表示不能发。"""
    if not (user.oa_openid and user.oa_subscribed and user.oa_window_opened_at):
        return 0
    if utcnow() - user.oa_window_opened_at > WINDOW:
        return 0
    return max(0, WINDOW_MAX - user.oa_window_sent)


def open_window(user: User) -> None:
    user.oa_window_opened_at = utcnow()
    user.oa_window_sent = 0


async def send_oa(s: AsyncSession, user: User, text: str) -> bool:
    """在窗口内发一条服务号客服消息，成功时计数。"""
    if window_left(user) <= 0:
        return False
    try:
        await oa.send_text(user.oa_openid, text)
    except WeChatAPIError as e:
        log.warning("服务号客服消息发送失败 user=%s：%s", user.id, e)
        if e.errcode in oa.WINDOW_ERRORS:
            user.oa_window_sent = WINDOW_MAX
            if e.errcode == oa.ERR_NOT_FOLLOWING:
                user.oa_subscribed = False
            await s.flush()
        return False
    except Exception as e:  # noqa: BLE001  超时、断网、返回的不是 JSON：这个通道先算没发成，换下一个通道
        log.warning("服务号客服消息发送出错 user=%s：%s", user.id, e.__class__.__name__)
        _net_error.set(True)
        return False
    user.oa_window_sent += 1
    await s.flush()
    return True


def fit_oa(text: str, more_link: str) -> str:
    if len(text) <= OA_TEXT_LIMIT:
        return text
    return text[: OA_TEXT_LIMIT - 20].rstrip() + "…\n" + more_link


def mp_link(text: str, path: str) -> str:
    st = get_settings()
    return oa.miniprogram_link(text, mp_appid=st.mp_appid, path=path, fallback_url=st.fallback_url)


async def send_mp(s: AsyncSession, user: User, page: str, values: dict[str, str]) -> bool:
    """用一次订阅额度发小程序订阅消息。values 的键是 title / time / note，按配置映射到模板字段。"""
    st = get_settings()
    tid = st.mp_reminder_template_id
    if not (user.mp_openid and tid):
        return False
    row = await credit_row(s, user.id, tid)
    if row.credits <= 0:
        return False
    data = {st.mp_reminder_template_fields[k]: v for k, v in values.items() if k in st.mp_reminder_template_fields}
    try:
        await mp.send_subscribe(user.mp_openid, tid, page, data)
    except WeChatAPIError as e:
        log.warning("订阅消息发送失败 user=%s：%s", user.id, e)
        if e.errcode == mp.ERR_NO_SUBSCRIPTION:
            row.credits = 0
            await s.flush()
        return False
    except Exception as e:  # noqa: BLE001  网络类错误：这个通道先算没发成
        log.warning("订阅消息发送出错 user=%s：%s", user.id, e.__class__.__name__)
        _net_error.set(True)
        return False
    row.credits -= 1
    await s.flush()
    return True


def _occ_page(occ: Occurrence) -> str:
    return f"pages/occurrence/index?id={occ.id}"


def compose_oa(r: Reminder, occ: Occurrence, nag: bool) -> str:
    link = mp_link("点这里确认", _occ_page(occ))
    if r.kind == "watch":
        return fit_oa(f"👀 盯到了「{r.title}」：{occ.content}", mp_link("在小程序里看", "pages/board/index"))
    if r.kind in ("agent", "followup"):
        body = occ.content or r.title
        return fit_oa(body, mp_link("在小程序里看全文", _occ_page(occ)))
    if r.kind == "habit" and not nag:
        return f"今天的「{r.title}」打卡了吗？做完回我一句「打了」，或{link}"
    note = f"\n{r.note}" if r.note else ""
    who = f"（{r.from_label}请我提醒你）" if r.from_label else ""
    if not nag:
        tail = f"\n\n做完回我一句「好了」，或{link}" if r.require_confirm else ""
        return f"⏰ {r.title}{who}{note}{tail}"
    if occ.nag_count == 0:
        return f"「{r.title}」还没确认，做完了吗？回我一句就行，或{link}"
    return f"再问一次：「{r.title}」搞定了吗？还要晚点的话，回我「十分钟后再提醒」。"


def compose_mp(r: Reminder, occ: Occurrence, nag: bool, user: User) -> dict[str, str]:
    from ..schemas import agent_name_of

    local = to_local(occ.scheduled_at, user.timezone)
    title = r.title if not nag else f"还没确认：{r.title}"
    if r.kind == "watch":
        title, note = f"盯到了：{r.title}", (occ.content or "有变化，点开看")
    elif r.kind == "followup":
        title, note = f"{agent_name_of(user)}想问问你", r.title
    elif r.kind == "habit" and not nag:
        title, note = f"今天{r.title}了吗", "打卡点这里"
    elif r.kind == "agent":
        note = "内容已生成，点开查看"
    elif r.require_confirm:
        note = r.note or "做完点开确认"
    else:
        note = r.note or "到点啦"
    return {"title": title, "time": f"{local:%Y年%m月%d日 %H:%M}", "note": note}


async def deliver(s: AsyncSession, user: User, r: Reminder, occ: Occurrence, *, nag: bool) -> str | None:
    """发出提醒或追问，返回用的通道（oa / mp）或 None。发出去的内容记进聊天记录。"""
    oa_text = compose_oa(r, occ, nag)
    channel = None
    token = _net_error.set(False)
    try:
        if await send_oa(s, user, oa_text):
            channel = "oa"
        elif await send_mp(s, user, _occ_page(occ), compose_mp(r, occ, nag, user)):
            channel = "mp"
        if channel is None and _net_error.get():
            # 两个通道都没发成，且有网络错误：抛出去，提醒引擎隔一分钟重试（最多 3 次），不直接记成未送达
            raise DeliveryNetworkError("发送时网络出错")
    finally:
        _net_error.reset(token)
    if channel:
        from ..services import stickers

        key = stickers.for_reminder(r, nag=nag, nag_count=occ.nag_count)
        acts = [stickers.action(key)] if key else None
        s.add(Message(user_id=user.id, role="assistant", text=_plain(oa_text), channel="push", occurrence_id=occ.id,
                      actions=acts))
        await s.flush()
        # 到点提醒的表情只放进小程序聊天记录，不在服务号里另发一条：服务号 48 小时只能发 5 条，要留给提醒和追问
    return channel


async def send_heads_up(s: AsyncSession, user: User, r: Reminder) -> str | None:
    """有开始时间的事，开始前先叫一次。服务号窗口里有余量就发服务号；否则只有订阅额度还剩 2 次以上才用，
    留一次给正点那条（正点那条更要紧）。"""
    local = to_local(r.next_fire_at, user.timezone)
    mins = max(1, round((r.next_fire_at - utcnow()).total_seconds() / 60))
    text = f"⏳ 还有 {mins} 分钟：{r.title}（{local:%H:%M}）" + (f"\n{r.lead_note}" if r.lead_note else "")
    channel = None
    if window_left(user) >= 2 and await send_oa(s, user, text):  # 留至少 1 条给正点那条
        channel = "oa"
    else:
        tid = get_settings().mp_reminder_template_id
        row = await credit_row(s, user.id, tid) if (user.mp_openid and tid) else None
        if row is not None and row.credits >= 2 and await send_mp(
            s, user, "pages/board/index",
            {"title": f"{mins} 分钟后：{r.title}", "time": f"{local:%Y年%m月%d日 %H:%M}", "note": r.lead_note or "提前叫你一声"},
        ):
            channel = "mp"
    if channel:
        s.add(Message(user_id=user.id, role="assistant", text=text, channel="push"))
        await s.flush()
    return channel


async def send_free(s: AsyncSession, user: User, oa_text: str, page: str, mp_values: dict[str, str],
                    actions: list[dict] | None = None, record_always: bool = False) -> str | None:
    """发一条不属于某次提醒的主动消息（家人状态通知、后台任务结果等），同样先服务号后订阅消息。
    record_always：发不出去也记进聊天记录（小程序里能看到结果卡片）。"""
    channel = None
    if await send_oa(s, user, oa_text):
        channel = "oa"
    elif await send_mp(s, user, page, mp_values):
        channel = "mp"
    if channel or record_always:
        s.add(Message(user_id=user.id, role="assistant", text=_plain(oa_text), channel="push", actions=actions or None))
        await s.flush()
    return channel


def _plain(text: str) -> str:
    """去掉客服消息里的 <a> 标签，存进聊天记录给模型和小程序看。"""
    return re.sub(r"<a [^>]*>(.*?)</a>", r"\1", text)
