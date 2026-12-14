"""帮家人设提醒。

发起人在聊天里说「提醒我妈每天早上吃降压药」→ 生成邀请（还不是提醒）→ 发起人把小程序卡片转给对方
→ 对方点开、点「好，提醒我」→ 在对方名下建提醒，watcher 指向发起人。
之后对方确认或错过，都会通知发起人。
"""

import logging
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Invite, Occurrence, Reminder, User
from ..reminders import delivery
from ..reminders.schedule import next_fire, normalize_repeat, repeat_text
from ..timeutil import human_time, local_to_utc, parse_local, to_local, utcnow

log = logging.getLogger(__name__)

INVITE_DAYS = 7


async def create(s: AsyncSession, user: User, *, for_label: str, from_label: str, title: str,
                 at: str | None, repeat: dict | None, note: str = "") -> Invite:
    if bool(at) == bool(repeat):
        raise ValueError("at 和 repeat 要填且只填一个")
    payload = {"title": title.strip()[:100] or "提醒", "note": (note or "").strip(), "tz": user.timezone,
               "at": None, "repeat": None}
    if repeat:
        payload["repeat"] = normalize_repeat(repeat)
    else:
        when = local_to_utc(parse_local(at), user.timezone)
        if when <= utcnow():
            raise ValueError("这个时间已经过去了")
        payload["at"] = parse_local(at).strftime("%Y-%m-%d %H:%M")
    inv = Invite(
        token=secrets.token_urlsafe(12),
        from_user_id=user.id,
        for_label=(for_label or "TA").strip()[:32],
        from_label=(from_label or "家人").strip()[:32],
        payload=payload,
        expires_at=utcnow() + timedelta(days=INVITE_DAYS),
    )
    s.add(inv)
    await s.flush()
    return inv


def rule_text(inv: Invite) -> str:
    p = inv.payload
    if p.get("repeat"):
        return repeat_text(p["repeat"])
    when = local_to_utc(parse_local(p["at"]), p["tz"])
    return human_time(when, p["tz"])


async def last_status(s: AsyncSession, inv: Invite) -> str | None:
    if not inv.reminder_id:
        return None
    occ = (
        await s.execute(
            select(Occurrence).where(Occurrence.reminder_id == inv.reminder_id).order_by(Occurrence.id.desc()).limit(1)
        )
    ).scalar_one_or_none()
    if occ is None:
        return None
    tz = inv.payload.get("tz") or "Asia/Shanghai"
    if occ.status == "confirmed" and occ.confirmed_at:
        return f"{human_time(occ.confirmed_at, tz)} 已确认"
    if occ.status == "missed":
        return f"{human_time(occ.scheduled_at, tz)} 没确认"
    if occ.status in ("sent", "pending"):
        return "等确认"
    return None


async def invite_out(s: AsyncSession, inv: Invite, viewer: User) -> dict:
    status = inv.status
    if status == "pending" and inv.expires_at < utcnow():
        status = "expired"
    return {
        "token": inv.token,
        "title": inv.payload.get("title", ""),
        "rule_text": rule_text(inv),
        "note": inv.payload.get("note", ""),
        "for_label": inv.for_label,
        "from_label": inv.from_label,
        "status": status,
        "mine": inv.from_user_id == viewer.id,
        "last_status": await last_status(s, inv) if inv.from_user_id == viewer.id else None,
    }


async def accept(s: AsyncSession, inv: Invite, user: User) -> Reminder:
    if inv.status == "accepted" and inv.accepted_user_id == user.id and inv.reminder_id:
        return await s.get(Reminder, inv.reminder_id)
    if inv.status != "pending" or inv.expires_at < utcnow():
        raise ValueError("这个邀请已经失效了")
    if inv.from_user_id == user.id:
        raise ValueError("这是你自己发出的邀请，要发给对方点开")
    p = inv.payload
    r = Reminder(
        user_id=user.id, title=p["title"], note=p.get("note", ""), kind="notify", timezone=user.timezone,
        require_confirm=True, watcher_user_id=inv.from_user_id, from_label=inv.from_label,
        watcher_label=inv.for_label,
    )
    if p.get("repeat"):
        r.repeat = p["repeat"]
        r.next_fire_at = next_fire(r.repeat, user.timezone, utcnow())
    else:
        r.at = local_to_utc(parse_local(p["at"]), p["tz"])
        if r.at <= utcnow():
            raise ValueError("约定的时间已经过了，请对方重新设一个")
        r.next_fire_at = r.at
    s.add(r)
    await s.flush()
    inv.status, inv.accepted_user_id, inv.reminder_id = "accepted", user.id, r.id
    await s.flush()
    watcher = await s.get(User, inv.from_user_id)
    if watcher:
        await _notify(s, watcher, f"{inv.for_label}接受了：以后由我提醒 TA「{p['title']}」（{rule_text(inv)}）。",
                      f"{inv.for_label}已接受", "到点我会提醒 TA")
    return r


async def notify_watcher(s: AsyncSession, r: Reminder, occ: Occurrence, event: str) -> None:
    """event: confirmed | missed。尽力而为，发不出去只记日志。"""
    if not r.watcher_user_id:
        return
    watcher = await s.get(User, r.watcher_user_id)
    if watcher is None:
        return
    who = r.watcher_label or "TA"
    if event == "confirmed":
        t = to_local(occ.confirmed_at or utcnow(), watcher.timezone)
        text = f"{who}的「{r.title}」{t:%H:%M} 已确认 ✓"
        note = f"{t:%H:%M} 已确认"
    else:
        text = f"{who}的「{r.title}」到现在还没确认，要不要打个电话问问？"
        note = "追问后仍没确认"
    await _notify(s, watcher, text, f"{who}·{r.title}", note)


async def _notify(s: AsyncSession, user: User, text: str, title: str, note: str) -> None:
    try:
        await delivery.send_free(
            s, user, text, "pages/me/index",
            {"title": title, "time": f"{to_local(utcnow(), user.timezone):%Y年%m月%d日 %H:%M}", "note": note},
            ai=False,
        )
    except Exception:  # noqa: BLE001
        log.exception("通知家人失败 user=%s", user.id)
