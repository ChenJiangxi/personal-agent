"""把一条主动消息送到用户手上。

通道按顺序尝试：
1. 服务号客服消息：用户最近一次发消息后 48 小时内、且这段时间里发出不到 5 条
2. 小程序订阅消息：用户在小程序里攒下的一次性订阅额度
都不行就返回 None，由调用方记为未送达，用户下次打开看板时能看到。

名额怎么分（oa_allowed / mp_allowed，2026-12-13）：到点提醒最要紧，有名额就发；提前提醒、追问、早报、晚间小结、
后台任务结果这些，只在「发完这条，剩下的还够这段时间里每个到点提醒」时才发。原来各发各的：模拟忙碌的一天
（四件有时间的事、早报、晚间小结），用户不回话时 9 点那件的两次追问就把 5 个名额用光，5 个到点提醒只送到 1 个。
最后一个名额发出去、后面还有提醒时，消息末尾请用户回一句（用户回话后窗口和名额重新算）。
"""

import contextvars
import logging
import re
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Message, Occurrence, Reminder, User
from ..services.users import credit_row, credits as user_credits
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
OA_RESERVE_HORIZON = timedelta(hours=18)  # 只为未来 18 小时内的正点提醒预留服务号名额，不因两天后的提醒卡死今天的邮件/早报
MP_RESERVE_HORIZON = timedelta(hours=24)  # 小程序订阅额度为未来 24 小时内的正点提醒预留
OA_TEXT_LIMIT = 600  # 一条客服消息里放的字数上限
OA_BYTE_LIMIT = 1950  # 微信客服文本硬上限 2048 字节（留出末尾追回/提示语余量）


def window_left(user: User) -> int:
    """服务号窗口里还能发几条；0 表示不能发。"""
    if not (user.oa_openid and user.oa_subscribed and user.oa_window_opened_at):
        return 0
    if utcnow() - user.oa_window_opened_at > WINDOW:
        return 0
    return max(0, WINDOW_MAX - user.oa_window_sent)


ONTIME_KINDS = ("notify", "agent", "habit")  # 「到点提醒」：用户自己设的；跟进（followup）是它自己想问的，排在后面


async def _ontime_ahead(s: AsyncSession, user: User, until, exclude_id: int | None = None) -> int:
    """从现在到 until 之间，还有几个到点提醒要发。"""
    q = select(func.count()).select_from(Reminder).where(
        Reminder.user_id == user.id, Reminder.status == "active", Reminder.kind.in_(ONTIME_KINDS),
        Reminder.next_fire_at > utcnow(), Reminder.next_fire_at <= until)
    if exclude_id:
        q = q.where(Reminder.id != exclude_id)
    return (await s.execute(q)).scalar_one()


async def _mp_credits(s: AsyncSession, user: User) -> int:
    if not user.mp_openid:
        return 0
    return await user_credits(s, user.id)


async def oa_allowed(s: AsyncSession, user: User, kind: str, exclude_id: int | None = None) -> bool:
    """服务号窗口里能不能为这一类消息花一个名额。kind：ontime（到点提醒，有名额就发）、
    heads_up / nag / digest / extra（发完还要够这段时间里每个到点提醒）。"""
    left = window_left(user)
    if left <= 0:
        return False
    if kind == "ontime":
        return True
    # 只为未来 18 小时内的正点提醒预留名额（活跃用户隔天开口会刷新窗口），不因两天后的提醒卡死今天的播报
    horizon = min(user.oa_window_opened_at + WINDOW, utcnow() + OA_RESERVE_HORIZON)
    return left - 1 >= await _ontime_ahead(s, user, horizon, exclude_id)


async def mp_allowed(s: AsyncSession, user: User, kind: str, exclude_id: int | None = None) -> bool:
    """小程序订阅额度能不能花在这一类上：到点提醒有就用；别的要给接下来 24 小时里的到点提醒留够。"""
    credits = await _mp_credits(s, user)
    if credits <= 0:
        return False
    if kind == "ontime":
        return True
    ahead = await _ontime_ahead(s, user, utcnow() + MP_RESERVE_HORIZON, exclude_id)
    return credits - 1 >= ahead


def keep_alive_note(user: User, text: str) -> str:
    """这是服务号 48 小时窗口里最后一条主动名额：在末尾附一句轻量提示，避免用户无感断联。"""
    if window_left(user) != 1 or "推送名额" in text:
        return text
    note = "\n（这是服务号本轮最后一条主动消息，随便回我一句或发个表情，就能续满 5 条推送名额）"
    if len((text + note).encode("utf-8")) > 2048:
        return text
    return text + note


async def _keep_alive(s: AsyncSession, user: User, text: str, exclude_id: int | None) -> str:
    return keep_alive_note(user, text)


def open_window(user: User) -> None:
    user.oa_window_opened_at = utcnow()
    user.oa_window_sent = 0


async def send_oa(s: AsyncSession, user: User, text: str, *, ai: bool = False) -> bool:
    """在窗口内发一条服务号客服消息，成功时计数。默认 ai=False，不附带微信第三方 AI 标识。"""
    if window_left(user) <= 0:
        return False
    try:
        await oa.send_text(user.oa_openid, text, ai=ai)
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


def _clip_utf8(text: str, max_bytes: int) -> str:
    """按字节上限截断，不把多字节字符劈成乱码。"""
    if max_bytes <= 0:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore")


def fit_oa(text: str, more_link: str, *, suffix: str = "") -> str:
    """控制客服文本消息同时不超过字数与 2048 UTF-8 字节限制；超长时截断正文并保留结尾链接与提示。"""
    suffix_bytes = len(suffix.encode("utf-8"))
    if suffix_bytes > OA_BYTE_LIMIT:
        return _clip_utf8(text + suffix, OA_BYTE_LIMIT)
    if len(text) <= OA_TEXT_LIMIT and len(text.encode("utf-8")) + suffix_bytes <= OA_BYTE_LIMIT:
        return text + suffix
    tail = (f"…\n{more_link}" if more_link else "…") + suffix
    tail_bytes = len(tail.encode("utf-8"))
    if tail_bytes >= OA_BYTE_LIMIT:
        return _clip_utf8(suffix or tail, OA_BYTE_LIMIT)
    head = text[: max(0, OA_TEXT_LIMIT - 20)]
    head = _clip_utf8(head, OA_BYTE_LIMIT - tail_bytes).rstrip()
    return head + tail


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


def compose_oa(r: Reminder, occ: Occurrence, nag: bool, *, user_title: str | None = None) -> str:
    link = mp_link("点这里确认", _occ_page(occ))
    prefix = f"{user_title}，" if user_title else ""
    if r.kind == "watch":
        return fit_oa(f"👀 盯到了「{r.title}」：{occ.content}", mp_link("在小程序里看", "pages/board/index"))
    if r.kind in ("agent", "followup"):
        body = occ.content or r.title
        return fit_oa(body, mp_link("在小程序里看全文", _occ_page(occ)))
    if r.kind == "habit" and not nag:
        return fit_oa(f"{prefix}今天的「{r.title}」打卡了吗？", "", suffix=f"做完回我一句「打了」，或{link}")
    note = f"\n{r.note}" if r.note else ""
    who = f"（{r.from_label}请我提醒你）" if r.from_label else ""
    if not nag:
        tail = f"\n\n做完回我一句「好了」，或{link}" if r.require_confirm else ""
        return fit_oa(f"⏰ {r.title}{who}{note}", "", suffix=tail)
    if occ.nag_count == 0:
        return fit_oa(f"{prefix}「{r.title}」还没确认，做完了吗？", "", suffix=f"回我一句就行，或{link}")
    return fit_oa(f"{prefix}再问一次：「{r.title}」搞定了吗？还要晚点的话，回我「十分钟后再提醒」。", "")


_GREET_PREFIX = re.compile(
    r"^(?:早上好|早安|上午好|中午好|下午好|晚上好|晚安|嗨|哈喽|你好|早)(?:[^\s，,！!。、:：；;]{0,4})[，,！!。、:：；;\s]*"
)
_LIST_BULLET = re.compile(r"^\s*(?:[#>*•\-–—]+|\d+[.、)）])\s*")


def mp_snippet(text: str | None, *, title: str = "", limit: int = 20) -> str:
    """把正文压缩成适合小程序订阅消息 thing 字段（<=20 字、无换行/Markdown）的真实内容摘要。"""
    if not text:
        return ""
    s = _plain(str(text))
    s = re.sub(r"[*_`]+|~~", "", s)
    lines = []
    for raw in s.splitlines():
        line = _LIST_BULLET.sub("", raw).strip()
        if line:
            lines.append(line)
    s = "；".join(lines)
    s = re.sub(r"\s+", " ", s).strip()
    if title:
        t = title.strip()
        if t and s.startswith(t):
            rest = s[len(t):].lstrip(" ：:，,。；;-—")
            if rest.startswith("（") and rest.endswith("）") and len(rest) > 2:
                rest = rest[1:-1].strip()
            elif rest.startswith("(") and rest.endswith(")") and len(rest) > 2:
                rest = rest[1:-1].strip()
            if rest:
                s = rest
    stripped = _GREET_PREFIX.sub("", s).strip(" ：:，,。!！；;")
    if stripped:
        s = stripped
    if not s:
        return ""
    return s if len(s) <= limit else s[: limit - 1] + "…"


def compose_mp(r: Reminder, occ: Occurrence, nag: bool, user: User) -> dict[str, str]:
    from ..schemas import agent_name_of

    local = to_local(occ.scheduled_at, user.timezone)
    title = r.title if not nag else f"还没确认：{r.title}"
    if r.kind == "watch":
        title = f"盯到了：{r.title}"
        note = mp_snippet(occ.content, title=r.title) or "有变化，点开看"
    elif r.kind == "followup":
        title = f"{agent_name_of(user)}想问问你"
        note = mp_snippet(occ.content, title=r.title) or mp_snippet(r.title) or "点开查看"
    elif r.kind == "habit" and not nag:
        title = f"今天{r.title}了吗"
        note = mp_snippet(r.note) or "打卡点这里"
    elif r.kind == "agent":
        note = mp_snippet(occ.content, title=r.title) or mp_snippet(r.note) or "点开查看详情"
    elif r.require_confirm:
        note = mp_snippet(r.note) or "做完点开确认"
    else:
        note = mp_snippet(r.note) or "到点啦"
    return {"title": title, "time": f"{local:%Y年%m月%d日 %H:%M}", "note": note}


async def deliver(s: AsyncSession, user: User, r: Reminder, occ: Occurrence, *, nag: bool) -> str | None:
    """发出提醒或追问，返回用的通道（oa / mp）或 None。发出去的内容记进聊天记录。"""
    oa_text = compose_oa(r, occ, nag, user_title=user.user_title)
    kind = "nag" if nag else ("extra" if r.kind == "followup" else "ontime")
    channel = None
    token = _net_error.set(False)
    try:
        if await oa_allowed(s, user, kind, exclude_id=r.id) and await send_oa(
                s, user, keep_alive_note(user, oa_text), ai=False):
            channel = "oa"
        elif await mp_allowed(s, user, kind, exclude_id=r.id) and await send_mp(
                s, user, _occ_page(occ), compose_mp(r, occ, nag, user)):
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
    """有开始时间的事，开始前先叫一次。名额要先留够正点那条和这段时间里别的到点提醒（见 oa_allowed / mp_allowed）。"""
    local = to_local(r.next_fire_at, user.timezone)
    mins = max(1, round((r.next_fire_at - utcnow()).total_seconds() / 60))
    text = f"⏳ 还有 {mins} 分钟：{r.title}（{local:%H:%M}）" + (f"\n{r.lead_note}" if r.lead_note else "")
    channel = None
    # 正点那条也算在「后面的到点提醒」里，会给它留名额
    if await oa_allowed(s, user, "heads_up") and await send_oa(s, user, keep_alive_note(user, fit_oa(text, "")), ai=False):
        channel = "oa"
    else:
        if await mp_allowed(s, user, "heads_up") and await send_mp(
            s, user, "pages/board/index",
            {"title": f"{mins} 分钟后：{r.title}", "time": f"{local:%Y年%m月%d日 %H:%M}", "note": r.lead_note or "提前叫你一声"},
        ):
            channel = "mp"
    if channel:
        s.add(Message(user_id=user.id, role="assistant", text=text, channel="push"))
        await s.flush()
    return channel


async def send_free(s: AsyncSession, user: User, oa_text: str, page: str, mp_values: dict[str, str],
                    actions: list[dict] | None = None, record_always: bool = False, kind: str = "extra",
                    *, ai: bool = False) -> str | None:
    """发一条不属于某次提醒的主动消息（家人状态通知、后台任务结果等），同样先服务号后订阅消息。
    record_always：发不出去也记进聊天记录（小程序里能看到结果卡片）。"""
    channel = None
    if await oa_allowed(s, user, kind) and await send_oa(s, user, keep_alive_note(user, oa_text), ai=ai):
        channel = "oa"
    elif await mp_allowed(s, user, kind) and await send_mp(s, user, page, mp_values):
        channel = "mp"
    if channel or record_always:
        s.add(Message(user_id=user.id, role="assistant", text=_plain(oa_text), channel="push", actions=actions or None))
        await s.flush()
    return channel


def _plain(text: str) -> str:
    """去掉客服消息里的 <a> 标签，存进聊天记录给模型和小程序看。"""
    return re.sub(r"<a [^>]*>(.*?)</a>", r"\1", text)
